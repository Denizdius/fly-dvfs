/* grokbot cupti_vectoradd_test NVML logger: one row every 20 ms (NVML_PERIOD_MS), CLOCK_MONOTONIC ns.
 * Stops when STOPFILE exists. Read-only: never sets clocks or power limits.
 * usage: nvml_logger OUT.csv STOPFILE */
#include <nvml.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
static long long mono(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000000000LL + t.tv_nsec; }
int main(int argc, char** argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s OUT.csv STOPFILE\n", argv[0]); return 2; }
    long period_ns = (getenv("NVML_PERIOD_MS") ? atol(getenv("NVML_PERIOD_MS")) : 20) * 1000000L;
    if (nvmlInit_v2() != NVML_SUCCESS) { fprintf(stderr, "nvmlInit failed\n"); return 1; }
    nvmlDevice_t h; nvmlDeviceGetHandleByIndex_v2(0, &h);
    char name[96] = "", drv[96] = ""; nvmlDeviceGetName(h, name, sizeof name); nvmlSystemGetDriverVersion(drv, sizeof drv);
    unsigned int lim = 0, maxlim = 0, minlim = 0; nvmlDeviceGetEnforcedPowerLimit(h, &lim); nvmlDeviceGetPowerManagementLimitConstraints(h, &minlim, &maxlim);
    char meta[4096]; snprintf(meta, sizeof meta, "%s.meta", argv[1]);
    FILE* m = fopen(meta, "w"); fprintf(m, "name=%s\ndriver=%s\nenforced_power_limit_mw=%u\nmax_power_limit_mw=%u\nperiod_ms=%ld\n", name, drv, lim, maxlim, period_ns / 1000000L); fclose(m);
    FILE* f = fopen(argv[1], "w");
    fprintf(f, "mono_ns,power_mw,power_inst_mw,energy_mj,sm_mhz,mem_mhz,mem_used_mib,util_gpu,util_mem,temp_c,pstate\n");
    long long next = mono(); int n = 0;
    while (access(argv[2], F_OK) != 0) {
        long long t = mono();
        unsigned int p = 0, sm = 0, mc = 0, temp = 0; unsigned long long e = 0; nvmlMemory_t mem = {0}; nvmlUtilization_t u = {0}; nvmlPstates_t ps = NVML_PSTATE_UNKNOWN;
        nvmlFieldValue_t fv; fv.fieldId = NVML_FI_DEV_POWER_INSTANT; fv.scopeId = 0;
        nvmlDeviceGetPowerUsage(h, &p);
        long long inst = (nvmlDeviceGetFieldValues(h, 1, &fv) == NVML_SUCCESS && fv.nvmlReturn == NVML_SUCCESS) ? (long long)fv.value.uiVal : -1;
        nvmlDeviceGetTotalEnergyConsumption(h, &e);
        nvmlDeviceGetClockInfo(h, NVML_CLOCK_SM, &sm); nvmlDeviceGetClockInfo(h, NVML_CLOCK_MEM, &mc);
        nvmlDeviceGetMemoryInfo(h, &mem); nvmlDeviceGetUtilizationRates(h, &u);
        nvmlDeviceGetTemperature(h, NVML_TEMPERATURE_GPU, &temp); nvmlDeviceGetPerformanceState(h, &ps);
        fprintf(f, "%lld,%u,%lld,%llu,%u,%u,%.1f,%u,%u,%u,%d\n", t, p, inst, e, sm, mc, mem.used / 1048576.0, u.gpu, u.memory, temp, (int)ps);
        if (++n % 250 == 0) fflush(f);
        next += period_ns; long long d = next - mono();
        if (d > 0) { struct timespec s = {d / 1000000000LL, d % 1000000000LL}; nanosleep(&s, NULL); } else next = mono();
    }
    fclose(f); nvmlShutdown(); return 0;
}
