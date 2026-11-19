// Standalone CUPTI PM sampling toggler (fly-dvfs-grokbot, toggle test).
// Uses the same CUPTI PM sampling calls, metrics, 64 MiB KEEP_OLDEST buffer and
// trigger logic as sampler.cc at bece6f9, but in its own single-threaded
// process with its own CUDA context, so it can run on an idle GPU and while an
// uninstrumented vLLM process runs. PM counters are device-wide.
// Schedule: CTX_S seconds context only (control), then repeat
//   Enable -> SetConfig -> CounterDataImageInitialize -> Start -> ON_S seconds
//   of DecodeData every 20 ms -> final Decode -> Stop -> Disable -> OFF_S seconds,
// until STOP_FILE exists (checked every 20 ms; a running ON phase is closed).
// Every CUPTI call is logged with CLOCK_MONOTONIC and CLOCK_REALTIME ns, enter
// and exit, to EVENTS (csv).
#include <cuda.h>
#include <cupti.h>
#include <cupti_pmsampling.h>
#include <cupti_profiler_host.h>
#include <cupti_profiler_target.h>
#include <cupti_target.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

static FILE* g_ev = nullptr;
static FILE* g_smp = nullptr;
static int g_cycle = -1;
static const char* kMetricNames[] = {"sm__cycles_active.sum", "sm__cycles_elapsed.sum", "dram__bytes.sum"};
static CUpti_Profiler_Host_Object* g_host = nullptr;
static CUpti_PmSampling_Object* g_sampler = nullptr;
static std::vector<uint8_t> g_image, g_config;
static bool g_use_time = true;
static uint64_t g_interval = 250000000ULL;
static int g_dev = 0;

static uint64_t now_ns(clockid_t c) { timespec t; clock_gettime(c, &t); return (uint64_t)t.tv_sec * 1000000000ULL + t.tv_nsec; }
static void ev(const char* call, const char* site, int status, const char* note = "") {
    fprintf(g_ev, "%llu,%llu,%d,%s,%s,%d,%s\n", (unsigned long long)now_ns(CLOCK_MONOTONIC),
            (unsigned long long)now_ns(CLOCK_REALTIME), g_cycle, call, site, status, note);
    fflush(g_ev);
}
static std::string errstr(CUptiResult s) { const char* t = nullptr; cuptiGetResultString(s, &t); return t ? t : std::to_string((int)s); }
#define TRACED(name, expr) ([&]() { ev(name, "enter", 0); CUptiResult _r = (expr); ev(name, "exit", (int)_r, _r == CUPTI_SUCCESS ? "" : errstr(_r).c_str()); return _r; }())
static void die(const char* what, CUptiResult r) { fprintf(stderr, "[toggler] %s: %s\n", what, errstr(r).c_str()); ev("fatal", what, (int)r); exit(2); }
static uint64_t env_u64(const char* n, uint64_t d) { const char* e = getenv(n); return (e && *e) ? strtoull(e, nullptr, 10) : d; }
static double env_d(const char* n, double d) { const char* e = getenv(n); return (e && *e) ? atof(e) : d; }
static bool exists(const char* p) { struct stat st; return p && stat(p, &st) == 0; }

static CUptiResult apply_config() {
    CUpti_PmSampling_SetConfig_Params p{CUpti_PmSampling_SetConfig_Params_STRUCT_SIZE};
    p.pPmSamplingObject = g_sampler; p.configSize = g_config.size(); p.pConfig = g_config.data();
    p.hardwareBufferSize = 64 * 1024 * 1024; p.samplingInterval = g_interval;
    p.triggerMode = g_use_time ? CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_TIME_INTERVAL : CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_SYSCLK_INTERVAL;
    p.hwBufferAppendMode = CUPTI_PM_SAMPLING_HARDWARE_BUFFER_APPEND_MODE_KEEP_OLDEST;
    return TRACED("cuptiPmSamplingSetConfig", cuptiPmSamplingSetConfig(&p));
}
static void enable() {
    CUpti_PmSampling_Enable_Params p{CUpti_PmSampling_Enable_Params_STRUCT_SIZE}; p.deviceIndex = g_dev;
    CUptiResult r = TRACED("cuptiPmSamplingEnable", cuptiPmSamplingEnable(&p)); if (r) die("enable", r);
    g_sampler = p.pPmSamplingObject;
}
static void stop_disable() {
    if (!g_sampler) return;
    CUpti_PmSampling_Stop_Params s{CUpti_PmSampling_Stop_Params_STRUCT_SIZE}; s.pPmSamplingObject = g_sampler;
    TRACED("cuptiPmSamplingStop", cuptiPmSamplingStop(&s));
    CUpti_PmSampling_Disable_Params d{CUpti_PmSampling_Disable_Params_STRUCT_SIZE}; d.pPmSamplingObject = g_sampler;
    TRACED("cuptiPmSamplingDisable", cuptiPmSamplingDisable(&d));
    g_sampler = nullptr;
}
static void init_image() {
    CUpti_PmSampling_GetCounterDataSize_Params ds{CUpti_PmSampling_GetCounterDataSize_Params_STRUCT_SIZE};
    ds.pPmSamplingObject = g_sampler; ds.numMetrics = 3; ds.pMetricNames = kMetricNames; ds.maxSamples = 128;
    CUptiResult r = TRACED("cuptiPmSamplingGetCounterDataSize", cuptiPmSamplingGetCounterDataSize(&ds)); if (r) die("datasize", r);
    g_image.assign(ds.counterDataSize, 0);
    CUpti_PmSampling_CounterDataImage_Initialize_Params ii{CUpti_PmSampling_CounterDataImage_Initialize_Params_STRUCT_SIZE};
    ii.pPmSamplingObject = g_sampler; ii.counterDataSize = g_image.size(); ii.pCounterData = g_image.data();
    r = TRACED("cuptiPmSamplingCounterDataImageInitialize", cuptiPmSamplingCounterDataImageInitialize(&ii)); if (r) die("imageinit", r);
}
static void start() {
    CUpti_PmSampling_Start_Params p{CUpti_PmSampling_Start_Params_STRUCT_SIZE}; p.pPmSamplingObject = g_sampler;
    CUptiResult r = TRACED("cuptiPmSamplingStart", cuptiPmSamplingStart(&p)); if (r) die("start", r);
}
static int decode_once() {
    CUpti_PmSampling_DecodeData_Params d{CUpti_PmSampling_DecodeData_Params_STRUCT_SIZE};
    d.pPmSamplingObject = g_sampler; d.pCounterDataImage = g_image.data(); d.counterDataImageSize = g_image.size();
    CUptiResult r = TRACED("cuptiPmSamplingDecodeData", cuptiPmSamplingDecodeData(&d));
    if (r != CUPTI_SUCCESS && r != CUPTI_ERROR_OUT_OF_MEMORY) return 0;
    CUpti_PmSampling_GetCounterDataInfo_Params info{CUpti_PmSampling_GetCounterDataInfo_Params_STRUCT_SIZE};
    info.pCounterDataImage = g_image.data(); info.counterDataImageSize = g_image.size();
    if (TRACED("cuptiPmSamplingGetCounterDataInfo", cuptiPmSamplingGetCounterDataInfo(&info)) != CUPTI_SUCCESS) return 0;
    size_t n = info.numCompletedSamples;
    uint64_t mono = now_ns(CLOCK_MONOTONIC);
    for (size_t i = 0; i < n; ++i) {
        CUpti_PmSampling_CounterData_GetSampleInfo_Params si{CUpti_PmSampling_CounterData_GetSampleInfo_Params_STRUCT_SIZE};
        si.pPmSamplingObject = g_sampler; si.pCounterDataImage = g_image.data(); si.counterDataImageSize = g_image.size(); si.sampleIndex = i;
        if (cuptiPmSamplingCounterDataGetSampleInfo(&si) != CUPTI_SUCCESS) continue;
        double v[3] = {};
        CUpti_Profiler_Host_EvaluateToGpuValues_Params e{CUpti_Profiler_Host_EvaluateToGpuValues_Params_STRUCT_SIZE};
        e.pHostObject = g_host; e.pCounterDataImage = g_image.data(); e.counterDataImageSize = g_image.size();
        e.ppMetricNames = kMetricNames; e.numMetrics = 3; e.rangeIndex = i; e.pMetricValues = v;
        if (cuptiProfilerHostEvaluateToGpuValues(&e) != CUPTI_SUCCESS) continue;
        fprintf(g_smp, "{\"cycle\":%d,\"decode_mono_ns\":%llu,\"idx\":%zu,\"sm_active\":%.0f,\"sm_elapsed\":%.0f,\"dram_bytes\":%.0f,\"gpu_start_ns\":%llu,\"gpu_end_ns\":%llu}\n",
                g_cycle, (unsigned long long)mono, i, v[0], v[1], v[2], (unsigned long long)si.startTimestamp, (unsigned long long)si.endTimestamp);
    }
    fflush(g_smp);
    if (n > 0) {  // reinitialize the image for the next batch (as sampler.cc does)
        CUpti_PmSampling_CounterDataImage_Initialize_Params ii{CUpti_PmSampling_CounterDataImage_Initialize_Params_STRUCT_SIZE};
        ii.pPmSamplingObject = g_sampler; ii.counterDataSize = g_image.size(); ii.pCounterData = g_image.data();
        TRACED("cuptiPmSamplingCounterDataImageInitialize", cuptiPmSamplingCounterDataImageInitialize(&ii));
    }
    return (int)n;
}
static void sleep_until(uint64_t t, const char* stopf) {
    while (now_ns(CLOCK_MONOTONIC) < t && !exists(stopf)) usleep(20000);
}

int main() {
    g_ev = fopen(getenv("TOGGLE_EVENTS"), "w"); g_smp = fopen(getenv("TOGGLE_SAMPLES"), "w");
    if (!g_ev || !g_smp) { fprintf(stderr, "set TOGGLE_EVENTS and TOGGLE_SAMPLES\n"); return 1; }
    fprintf(g_ev, "mono_ns,real_ns,cycle,call,site,status,note\n");
    const char* stopf = getenv("TOGGLE_STOP_FILE");
    double on_s = env_d("TOGGLE_ON_S", 5), off_s = env_d("TOGGLE_OFF_S", 5), ctx_s = env_d("TOGGLE_CTX_S", 20);
    ev("process", "start", 0);
    CUdevice dev; CUcontext ctx;
    if (cuInit(0) || cuDeviceGet(&dev, g_dev) || cuDevicePrimaryCtxRetain(&ctx, dev) || cuCtxSetCurrent(ctx)) { fprintf(stderr, "cuda init failed\n"); return 1; }
    ev("cuda_context", "ready", 0);
    CUpti_Profiler_DeviceSupported_Params sup{CUpti_Profiler_DeviceSupported_Params_STRUCT_SIZE};
    sup.cuDevice = dev; sup.api = CUPTI_PROFILER_PM_SAMPLING;
    CUptiResult r = TRACED("cuptiProfilerDeviceSupported", cuptiProfilerDeviceSupported(&sup));
    if (r || sup.isSupported != CUPTI_PROFILER_CONFIGURATION_SUPPORTED) die("not supported", r);
    CUpti_Profiler_Initialize_Params pi{CUpti_Profiler_Initialize_Params_STRUCT_SIZE};
    if ((r = TRACED("cuptiProfilerInitialize", cuptiProfilerInitialize(&pi)))) die("profiler init", r);
    CUpti_Device_GetChipName_Params chip{CUpti_Device_GetChipName_Params_STRUCT_SIZE}; chip.deviceIndex = g_dev;
    if ((r = TRACED("cuptiDeviceGetChipName", cuptiDeviceGetChipName(&chip)))) die("chip", r);
    std::string chipname = chip.pChipName;
    CUpti_PmSampling_GetCounterAvailability_Params av{CUpti_PmSampling_GetCounterAvailability_Params_STRUCT_SIZE}; av.deviceIndex = g_dev;
    if ((r = TRACED("cuptiPmSamplingGetCounterAvailability", cuptiPmSamplingGetCounterAvailability(&av)))) die("avail", r);
    std::vector<uint8_t> avimg(av.counterAvailabilityImageSize); av.pCounterAvailabilityImage = avimg.data();
    if ((r = TRACED("cuptiPmSamplingGetCounterAvailability", cuptiPmSamplingGetCounterAvailability(&av)))) die("avail2", r);
    CUpti_Profiler_Host_Initialize_Params hi{CUpti_Profiler_Host_Initialize_Params_STRUCT_SIZE};
    hi.profilerType = CUPTI_PROFILER_TYPE_PM_SAMPLING; hi.pChipName = chipname.c_str(); hi.pCounterAvailabilityImage = avimg.data();
    if ((r = TRACED("cuptiProfilerHostInitialize", cuptiProfilerHostInitialize(&hi)))) die("host init", r);
    g_host = hi.pHostObject;
    CUpti_Profiler_Host_ConfigAddMetrics_Params add{CUpti_Profiler_Host_ConfigAddMetrics_Params_STRUCT_SIZE};
    add.pHostObject = g_host; add.ppMetricNames = kMetricNames; add.numMetrics = 3;
    if ((r = TRACED("cuptiProfilerHostConfigAddMetrics", cuptiProfilerHostConfigAddMetrics(&add)))) die("addmetrics", r);
    CUpti_Profiler_Host_GetConfigImageSize_Params cs{CUpti_Profiler_Host_GetConfigImageSize_Params_STRUCT_SIZE}; cs.pHostObject = g_host;
    if ((r = TRACED("cuptiProfilerHostGetConfigImageSize", cuptiProfilerHostGetConfigImageSize(&cs)))) die("cfgsize", r);
    g_config.resize(cs.configImageSize);
    CUpti_Profiler_Host_GetConfigImage_Params ci{CUpti_Profiler_Host_GetConfigImage_Params_STRUCT_SIZE};
    ci.pHostObject = g_host; ci.pConfigImage = g_config.data(); ci.configImageSize = g_config.size();
    if ((r = TRACED("cuptiProfilerHostGetConfigImage", cuptiProfilerHostGetConfigImage(&ci)))) die("cfgimg", r);
    fprintf(stderr, "[toggler] chip %s, context-only control %.1f s, then %.1f s on / %.1f s off\n", chipname.c_str(), ctx_s, on_s, off_s);

    sleep_until(now_ns(CLOCK_MONOTONIC) + (uint64_t)(ctx_s * 1e9), stopf);
    std::string mode = getenv("FLYDVFS_TRIGGER") ? getenv("FLYDVFS_TRIGGER") : "auto";
    bool trigger_chosen = false;
    for (g_cycle = 0; !exists(stopf); ++g_cycle) {
        uint64_t t_on = now_ns(CLOCK_MONOTONIC);
        ev("phase", "on_begin", 0);
        enable();
        if (!trigger_chosen) {
            g_use_time = mode != "sysclk";
            g_interval = g_use_time ? env_u64("FLYDVFS_INTERVAL_NS", 250000000ULL) : env_u64("FLYDVFS_INTERVAL_CYCLES", 100000000ULL);
            r = apply_config();
            if (r && g_use_time && mode == "auto") {
                fprintf(stderr, "[toggler] GPU time trigger rejected (%s), using SYSCLK\n", errstr(r).c_str());
                stop_disable(); enable();
                g_use_time = false; g_interval = env_u64("FLYDVFS_INTERVAL_CYCLES", 100000000ULL);
                r = apply_config();
            }
            if (r) die("setconfig", r);
            trigger_chosen = true;
            char note[96]; snprintf(note, sizeof note, "%s interval %llu", g_use_time ? "gpu_time" : "sysclk", (unsigned long long)g_interval);
            ev("trigger", note, 0);
            fprintf(stderr, "[toggler] trigger %s\n", note);
        } else if ((r = apply_config())) die("setconfig", r);
        init_image();
        start();
        uint64_t t_end = t_on + (uint64_t)(on_s * 1e9);
        int n = 0;
        while (now_ns(CLOCK_MONOTONIC) < t_end && !exists(stopf)) { n += decode_once(); usleep(20000); }
        n += decode_once();
        stop_disable();
        char note[32]; snprintf(note, sizeof note, "samples %d", n);
        ev("phase", "off_begin", 0, note);
        sleep_until(t_end + (uint64_t)(off_s * 1e9), stopf);
    }
    ev("phase", "stop_file", 0);
    CUpti_Profiler_Host_Deinitialize_Params hd{CUpti_Profiler_Host_Deinitialize_Params_STRUCT_SIZE}; hd.pHostObject = g_host;
    TRACED("cuptiProfilerHostDeinitialize", cuptiProfilerHostDeinitialize(&hd));
    CUpti_Profiler_DeInitialize_Params pd{CUpti_Profiler_DeInitialize_Params_STRUCT_SIZE};
    TRACED("cuptiProfilerDeInitialize", cuptiProfilerDeInitialize(&pd));
    cuDevicePrimaryCtxRelease(dev);
    ev("process", "exit", 0);
    fclose(g_ev); fclose(g_smp);
    return 0;
}
