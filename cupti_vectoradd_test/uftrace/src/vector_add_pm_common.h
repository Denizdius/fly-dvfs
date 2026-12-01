/* Shared helpers for the vector-add PM sampling binaries (continuous and 5 s on/off).
 * Sampler settings: 250 ms GPU-time interval (SYSCLK fallback with the equivalent cycle
 * count), 64 MiB hardware buffer, KEEP_OLDEST, metrics sm__cycles_active.sum,
 * sm__cycles_elapsed.sum, dram__bytes.sum, maxSamples 128, decode poll every 20 ms,
 * 100000 kernel launches. MARK / LOOP_GPU_MS prints are kept for the power-overlay plots.
 */
/*
 *  Copyright 2024 NVIDIA Corporation. All rights reserved
 *
 * This sample demonstrates the usage of the PM sampling feature in the CUDA Profiling Tools Interface (CUPTI).
 */

#ifdef _WIN32
#define strdup _strdup
#endif

#include <atomic>
#include <sstream>
#include <string.h>
#include <stdio.h>
#include <thread>
#include <chrono>
#include <stdexcept>

#include <cuda.h>
#include <cuda_runtime.h>

#include "pm_sampling.h"

__global__
void vectorAdd(const int *pA, const int *pB, int *pC, int N)
{
    int i = blockDim.x * blockIdx.x + threadIdx.x;
    if (i < N) {
        pC[i] = pA[i] + pB[i];
    }
}

std::atomic<bool> stopDecodeThread(false);

const int NUM_OF_ELEMS = 4096*4096*2;
const int THREAD_PER_BLOCKS = 512;

class VectorLaunchWorkLoad
{
    int m_numOfElements;
    int m_threadsPerBlock, m_blocksPerGrid;
    size_t m_size;

    int *pDeviceA, *pDeviceB, *pDeviceC;
    std::vector<int> pHostA, pHostB, pHostC;

public:
    VectorLaunchWorkLoad(int numElements = NUM_OF_ELEMS, int threadsPerBlock = THREAD_PER_BLOCKS) :
        m_numOfElements(numElements), m_threadsPerBlock(threadsPerBlock)
    {
        m_size = m_numOfElements * sizeof(int);
        m_blocksPerGrid = (m_numOfElements + m_threadsPerBlock - 1) / m_threadsPerBlock;
        pHostA.resize(m_numOfElements);
        pHostB.resize(m_numOfElements);
        pHostC.resize(m_numOfElements);
    }

    ~VectorLaunchWorkLoad() {}

    void InitializeVector(std::vector<int>& pVector)
    {
        for (int i = 0; i < m_numOfElements; i++) {
            pVector[i] = i;
        }
    }

    void CleanUp()
    {
        RUNTIME_API_CALL(cudaFree(pDeviceA));
        RUNTIME_API_CALL(cudaFree(pDeviceB));
        RUNTIME_API_CALL(cudaFree(pDeviceC));
    }

    void SetUp()
    {
        InitializeVector(pHostA);
        InitializeVector(pHostB);
        std::fill(pHostC.begin(), pHostC.end(), 0);

        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceA, m_size));
        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceB, m_size));
        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceC, m_size));

        RUNTIME_API_CALL(cudaMemcpy(pDeviceA, pHostA.data(), m_size, cudaMemcpyHostToDevice));
        RUNTIME_API_CALL(cudaMemcpy(pDeviceB, pHostB.data(), m_size, cudaMemcpyHostToDevice));
    }

    void TearDown()
    {
        RUNTIME_API_CALL(cudaMemcpy(pHostC.data(), pDeviceC, m_size, cudaMemcpyDeviceToHost));

        int sum;
        for (int i = 0; i < m_numOfElements; ++i)
        {
            sum  = pHostA[i] + pHostB[i];
            if (pHostC[i] != sum)
            {
                fprintf(stderr, "Error: Result verification failed.\n");
                exit(EXIT_FAILURE);
            }
        }
        printf("Result verification passed.\n");
        CleanUp();
    }

    cudaError_t LaunchKernel()
    {
        vectorAdd<<<m_blocksPerGrid, m_threadsPerBlock>>>(pDeviceA, pDeviceB, pDeviceC, m_numOfElements);
        return cudaGetLastError();
    }
};

struct ParsedArgs
{
    bool isDeviceIndexSet = false;
    bool isChipNameSet = false;
    int deviceIndex = 0;
    int queryBaseMetrics = 0;
    int querySinglePassMetricsSet = 0;
    int listMetricsInSinglePassSet = 0;
    std::string singlePassMetricsSetName;
    int queryMetricProperties = 0;
    std::string chipName;
    uint64_t samplingInterval = 250000000ULL; // 250 ms in ns for GPU_TIME trigger
    size_t hardwareBufferSize = 64ULL * 1024 * 1024; // 64 MiB
    uint64_t maxSamples = 128;
    CUpti_PmSampling_TriggerMode triggerMode = CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_TIME_INTERVAL;
    uint64_t sysclkEquivalent = 0; // filled after querying the device clock
    long decodePollMs = 20;
    bool exportPerfettoTrace = false;
    std::string perfettoFileName = "pm_sampling_perfetto.json";
    std::vector<const char*> metrics =
    {
        "sm__cycles_active.sum",
        "sm__cycles_elapsed.sum",
        "dram__bytes.sum"
    };
};

ParsedArgs parseArgs(int argc, char *argv[]);
void PmSamplingDeviceSupportStatus(CUdevice device);
int PmSamplingQueryMetrics(std::string chipName, std::vector<uint8_t>& counterAvailibilityImage, ParsedArgs& args);
void DecodeCounterData(
    std::vector<uint8_t>& counterDataImage,
    std::vector<const char*> metricsList,
    CuptiPmSampling& cuptiPmSamplingTarget,
    CuptiProfilerHost& pmSamplingHost,
    CUptiResult& result
);
void fillSysclkEquivalent(ParsedArgs& args);
CUptiResult setConfigWithFallback(CuptiPmSampling& target, std::vector<uint8_t>& configImage, ParsedArgs& args);
void printConfig(const ParsedArgs& args);
int runQueryOrCollection(int argc, char *argv[], int (*collect)(std::vector<uint8_t>&, ParsedArgs&));

void fillSysclkEquivalent(ParsedArgs& args)
{
    CUdevice dev = 0;
    DRIVER_API_CALL(cuDeviceGet(&dev, args.deviceIndex));
    int clockKHz = 0;
    DRIVER_API_CALL(cuDeviceGetAttribute(&clockKHz, CU_DEVICE_ATTRIBUTE_CLOCK_RATE, dev));
    // 250 ms * (clockKHz * 1000 Hz) / 1000
    args.sysclkEquivalent = (uint64_t)clockKHz * 250ULL;
    printf("DEVICE clock_khz=%d sysclk_cycles_for_250ms=%llu\n", clockKHz, (unsigned long long)args.sysclkEquivalent);
    fflush(stdout);
}

CUptiResult setConfigWithFallback(CuptiPmSampling& target, std::vector<uint8_t>& configImage, ParsedArgs& args)
{
    CUptiResult st = target.SetConfigRaw(configImage, args.hardwareBufferSize, args.samplingInterval, args.triggerMode);
    if (st != CUPTI_SUCCESS && args.triggerMode == CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_TIME_INTERVAL) {
        const char* errstr = nullptr;
        cuptiGetResultString(st, &errstr);
        printf("GPU_TIME trigger rejected (%s); falling back to SYSCLK interval %llu cycles\n",
               errstr ? errstr : "?", (unsigned long long)args.sysclkEquivalent);
        fflush(stdout);
        args.triggerMode = CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_SYSCLK_INTERVAL;
        args.samplingInterval = args.sysclkEquivalent;
        st = target.SetConfigRaw(configImage, args.hardwareBufferSize, args.samplingInterval, args.triggerMode);
    }
    return st;
}

void printConfig(const ParsedArgs& args)
{
    const char* tname = (args.triggerMode == CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_TIME_INTERVAL) ? "gpu_time" : "sysclk";
    printf("CONFIG trigger=%s interval=%llu hwbuf_mib=%zu maxSamples=%llu decode_poll_ms=%ld metrics=sm__cycles_active.sum,sm__cycles_elapsed.sum,dram__bytes.sum\n",
           tname, (unsigned long long)args.samplingInterval, args.hardwareBufferSize / (1024 * 1024),
           (unsigned long long)args.maxSamples, args.decodePollMs);
    fflush(stdout);
}

int runQueryOrCollection(int argc, char *argv[], int (*collect)(std::vector<uint8_t>&, ParsedArgs&))
{
    try
    {
        ParsedArgs args = parseArgs(argc, argv);
        DRIVER_API_CALL(cuInit(0));
        fillSysclkEquivalent(args);

        std::string chipName = args.chipName;
        std::vector<uint8_t> counterAvailibilityImage;
        if ((args.isDeviceIndexSet && args.deviceIndex >= 0) || !args.isChipNameSet)
        {
            CUdevice cuDevice;
            DRIVER_API_CALL(cuDeviceGet(&cuDevice, args.deviceIndex));
            PmSamplingDeviceSupportStatus(cuDevice);

            CuptiPmSampling::GetChipName(args.deviceIndex, chipName);
            CuptiPmSampling::GetCounterAvailabilityImage(args.deviceIndex, counterAvailibilityImage);
        }

        if (args.queryBaseMetrics || args.queryMetricProperties || args.querySinglePassMetricsSet || args.listMetricsInSinglePassSet)
        {
           return PmSamplingQueryMetrics(chipName, counterAvailibilityImage, args);
        }
        return collect(counterAvailibilityImage, args);
    }
    catch (const std::exception& e)
    {
        std::cerr << "Error: " << e.what() << std::endl;
        return 1;
    }
}

int PmSamplingQueryMetrics(std::string chipName, std::vector<uint8_t>& counterAvailibilityImage, ParsedArgs& args)
{
    CuptiProfilerHost pmSamplingHost;
    pmSamplingHost.SetUp(chipName, counterAvailibilityImage);

    if (args.querySinglePassMetricsSet)
    {
        std::vector<const char*> singlePassMetricsSets;
        CUPTI_API_CALL(pmSamplingHost.GetSupportedSinglePassMetricsSets(singlePassMetricsSets));
        printf("Single Pass Metrics Sets:\n");
        for (const auto& singlePassMetricsSet : singlePassMetricsSets)
        {
            printf("  %s\n", singlePassMetricsSet);
        }
        return 0;
    }

    if (args.listMetricsInSinglePassSet && !args.singlePassMetricsSetName.empty())
    {
        std::vector<std::string> metricsList;
        CUPTI_API_CALL(pmSamplingHost.GetMetricsInSinglePassSet(args.singlePassMetricsSetName.c_str(), metricsList));
        printf("Metrics in Single Pass Metrics Set %s:\n", args.singlePassMetricsSetName.c_str());
        for (const auto& metric : metricsList)
        {
            printf("  %s\n", metric.c_str());
        }
        return 0;
    }

    if (args.queryBaseMetrics)
    {
        std::vector<std::string> baseMetrics;
        CUPTI_API_CALL(pmSamplingHost.GetSupportedBaseMetrics(baseMetrics));
        printf("Base Metrics:\n");
        for (const auto& metric : baseMetrics)
        {
            printf("  %s\n", metric.c_str());
        }
        return 0;
    }

    if (args.queryMetricProperties)
    {
        for (const auto& metricName : args.metrics)
        {
            std::vector<std::string> subMetrics;
            CUPTI_API_CALL(pmSamplingHost.GetSubMetrics(metricName, subMetrics));
            printf("Sub Metrics for %s:\n", metricName);
            for (const auto& metric : subMetrics) {
                printf("  %s\n", metric.c_str());
            }

            std::string metricDescription;
            CUpti_MetricType metricType;
            CUPTI_API_CALL(pmSamplingHost.GetMetricProperties(metricName, metricType,metricDescription));

            printf("Metric Description: %s\n", metricDescription.c_str());
            printf("Metric Type: %s\n", metricType == CUPTI_METRIC_TYPE_COUNTER ? "Counter" : (metricType == CUPTI_METRIC_TYPE_RATIO) ? "Ratio" : "Throughput");
            printf("\n");
        }
        return 0;
    }

    pmSamplingHost.TearDown();
    return 0;
}

void DecodeCounterData( std::vector<uint8_t>& counterDataImage,
                        std::vector<const char*> metricsList,
                        CuptiPmSampling& cuptiPmSamplingTarget,
                        CuptiProfilerHost& pmSamplingHost,
                        CUptiResult& result)
{
    const long pollMs = 20;
    result = CUPTI_SUCCESS;
    while (!stopDecodeThread)
    {
        const char *errstr;
        result = cuptiPmSamplingTarget.DecodePmSamplingDataRaw(counterDataImage);
        if (result == CUPTI_ERROR_NOT_READY || result == CUPTI_ERROR_UNKNOWN)
        {
            result = CUPTI_SUCCESS;
            std::this_thread::sleep_for(std::chrono::milliseconds(pollMs));
            continue;
        }
        if (result != CUPTI_SUCCESS)
        {
            cuptiGetResultString(result, &errstr);
            std::cerr << "DecodePmSamplingData failed with error " << (errstr ? errstr : "?") << std::endl;
            return;
        }

        CUpti_PmSampling_GetCounterDataInfo_Params counterDataInfo {CUpti_PmSampling_GetCounterDataInfo_Params_STRUCT_SIZE};
        counterDataInfo.pCounterDataImage = counterDataImage.data();
        counterDataInfo.counterDataImageSize = counterDataImage.size();
        result = cuptiPmSamplingGetCounterDataInfo(&counterDataInfo);
        if (result != CUPTI_SUCCESS)
        {
            cuptiGetResultString(result, &errstr);
            std::cerr << "cuptiPmSamplingGetCounterDataInfo failed with error " << errstr << std::endl;
            return;
        }

        for (size_t sampleIndex = 0; sampleIndex < counterDataInfo.numCompletedSamples; ++sampleIndex)
        {
            pmSamplingHost.EvaluateCounterData(cuptiPmSamplingTarget.GetPmSamplerObject(), sampleIndex, metricsList, counterDataImage);
        }
        result = cuptiPmSamplingTarget.ResetCounterDataImage(counterDataImage);
        if (result != CUPTI_SUCCESS)
        {
            cuptiGetResultString(result, &errstr);
            std::cerr << "ResetCounterDataImage failed with error " << errstr << std::endl;
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(pollMs));
    }
    result = CUPTI_SUCCESS;
}

void PrintHelp()
{
    printf("Usage:\n");
    printf("  Query Metrics:\n");
    printf("    List Base Metrics : ./vector_add_pm_sampling --device/-d <deviceIndex> --chip/-c <chipname> --queryBaseMetrics/-q\n");
    printf("    List submetrics   : ./vector_add_pm_sampling --device/-d <deviceIndex> --chip/-c <chipname> --metrics/-m <metric1,metric2,...> --queryMetricsProp/-p\n");
    printf("    List single pass metrics sets : ./vector_add_pm_sampling --device/-d <deviceIndex> --chip/-c <chipname> --querySinglePassMetricsSet\n");
    printf("    List metrics in single pass metrics set : ./vector_add_pm_sampling --device/-d <deviceIndex> --chip/-c <chipname> --listMetricsInSinglePassSet <singlePassMetricsSetName>\n");
    printf("  Note: when device index flag is passed, the chip name flag will be ignored.\n");
    printf("  PM Sampling:\n");
    printf("    Collection: ./vector_add_pm_sampling --device/-d <deviceIndex> [--perfetto/-f] [--perfetto-file/-F <filename>]\n");
    printf("    Defaults: 100000 iterations, 250 ms interval, 64 MiB hardware buffer, maxSamples 128, 20 ms decode poll.\n");
    printf("  \n");
    printf("  Export Options:\n");
    printf("    --perfetto/-f                : Enable Perfetto trace export\n");
    printf("    --perfetto-file/-F <filename>: Specify Perfetto trace output filename (default: pm_sampling_perfetto.json)\n");
}

ParsedArgs parseArgs(int argc, char *argv[])
{
    ParsedArgs args;
    for (int i = 1; i < argc; i++)
    {
        std::string arg = argv[i];
        if (arg == "--device" || arg == "-d")
        {
            auto nextArg = argv[++i];
            if (!nextArg) {
                throw std::runtime_error("Missing value for --device flag.");
            }
            args.deviceIndex = std::stoi(nextArg);
            args.isDeviceIndexSet = true;
        }
        else if (arg == "--chip" || arg == "-c")
        {
            auto nextArg = argv[++i];
            if (!nextArg) {
                throw std::runtime_error("Missing value for --chip flag.");
            }
            args.chipName = std::string(nextArg);
            args.isChipNameSet = true;
        }
        else if (arg == "--queryBaseMetrics" || arg == "-q")
        {
            args.queryBaseMetrics = 1;
        }
        else if (arg == "--queryMetricsProp" || arg == "-p")
        {
            args.queryMetricProperties = 1;
        }
        else if (arg == "--querySinglePassMetricsSet")
        {
            args.querySinglePassMetricsSet = 1;
        }
        else if (arg == "--listMetricsInSinglePassSet")
        {
            auto nextArg = argv[++i];
            if (!nextArg) {
                throw std::runtime_error("Missing value for --listMetricsInSinglePassSet flag.");
            }
            args.listMetricsInSinglePassSet = 1;
            args.singlePassMetricsSetName = std::string(nextArg);
        }
        else if (arg == "--metrics" || arg == "-m")
        {
            auto nextArg = argv[++i];
            if (!nextArg) {
                throw std::runtime_error("Missing value for --metrics flag.");
            }
            std::stringstream ss(nextArg);
            std::string metric;
            args.metrics.clear();
            while (std::getline(ss, metric, ','))
            {
                args.metrics.push_back(strdup(metric.c_str()));
            }
        }
        else if (arg == "--perfetto" || arg == "-f")
        {
            args.exportPerfettoTrace = true;
        }
        else if (arg == "--perfetto-file" || arg == "-F")
        {
            auto nextArg = argv[++i];
            if (!nextArg) {
                throw std::runtime_error("Missing value for --perfetto-file flag.");
            }
            args.perfettoFileName = std::string(nextArg);
        }
        else if (arg == "--help" || arg == "-h")
        {
            PrintHelp();
            exit(EXIT_SUCCESS);
        }
        else
        {
            fprintf(stderr, "Invalid argument: %s\n", arg.c_str());
            PrintHelp();
            exit(EXIT_FAILURE);
        }
    }
    return args;
}

void PmSamplingDeviceSupportStatus(CUdevice device)
{
    CUpti_Profiler_DeviceSupported_Params params = { CUpti_Profiler_DeviceSupported_Params_STRUCT_SIZE };
    params.cuDevice = device;
    params.api = CUPTI_PROFILER_PM_SAMPLING;
    CUPTI_API_CALL(cuptiProfilerDeviceSupported(&params));

    if (params.isSupported != CUPTI_PROFILER_CONFIGURATION_SUPPORTED)
    {
        ::std::cerr << "Unable to profile on device " << device << ::std::endl;

        if (params.architecture == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tdevice architecture is not supported" << ::std::endl;
        }

        if (params.sli == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tdevice sli configuration is not supported" << ::std::endl;
        }

        if (params.vGpu == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tdevice vgpu configuration is not supported" << ::std::endl;
        }
        else if (params.vGpu == CUPTI_PROFILER_CONFIGURATION_DISABLED)
        {
            ::std::cerr << "\tdevice vgpu configuration disabled profiling support" << ::std::endl;
        }

        if (params.confidentialCompute == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tdevice confidential compute configuration is not supported" << ::std::endl;
        }

        if (params.cmp == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tNVIDIA Crypto Mining Processors (CMP) are not supported" << ::std::endl;
        }

        if (params.wsl == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tWSL is not supported" << ::std::endl;
        }

        if (params.sku == CUPTI_PROFILER_CONFIGURATION_UNSUPPORTED)
        {
            ::std::cerr << "\tSKU is not supported" << ::std::endl;
        }

        exit(EXIT_WAIVED);
    }
}
