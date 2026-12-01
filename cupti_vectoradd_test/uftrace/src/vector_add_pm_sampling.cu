/* Vector add with continuous CUPTI PM sampling.
 * 100000 kernel launches, 250 ms interval, 64 MiB buffer, maxSamples 128, 20 ms decode poll.
 */
#include "vector_add_pm_common.h"

int PmSamplingCollection(std::vector<uint8_t>& counterAvailibilityImage, ParsedArgs& args)
{
    std::string chipName;
    CuptiPmSampling::GetChipName(args.deviceIndex, chipName);

    CuptiProfilerHost pmSamplingHost;
    pmSamplingHost.SetUp(chipName, counterAvailibilityImage);

    std::vector<uint8_t> configImage;
    CUPTI_API_CALL(pmSamplingHost.CreateConfigImage(args.metrics, configImage));

    CuptiPmSampling cuptiPmSamplingTarget;
    cuptiPmSamplingTarget.SetUp(args.deviceIndex);

    // Try GPU-time 250 ms first; if CUPTI rejects it, use SYSCLK with the 250 ms equivalent cycle count.
    CUPTI_API_CALL(cuptiPmSamplingTarget.EnablePmSampling(args.deviceIndex));
    {
        CUptiResult st = setConfigWithFallback(cuptiPmSamplingTarget, configImage, args);
        if (st != CUPTI_SUCCESS) {
            const char* errstr = nullptr;
            cuptiGetResultString(st, &errstr);
            std::cerr << "cuptiPmSamplingSetConfig failed with error " << (errstr ? errstr : "?") << std::endl;
            return 1;
        }
        printConfig(args);
    }

    std::vector<uint8_t> counterDataImage;
    CUPTI_API_CALL(cuptiPmSamplingTarget.CreateCounterDataImage(args.maxSamples, args.metrics, counterDataImage));

    VectorLaunchWorkLoad vectorWorkLoad;
    vectorWorkLoad.SetUp();

    CUPTI_API_CALL(cuptiPmSamplingTarget.StartPmSampling());
    printMark("pm_start");
    stopDecodeThread = false;

    CUptiResult threadFuncResult;
    std::thread decodeThread(DecodeCounterData, std::ref(counterDataImage), std::ref(args.metrics), std::ref(cuptiPmSamplingTarget), std::ref(pmSamplingHost), std::ref(threadFuncResult));

    auto joinDecodeThread = [&]() {
        stopDecodeThread = true;
        decodeThread.join();
        if (threadFuncResult != CUPTI_SUCCESS)
        {
            const char *errstr;
            cuptiGetResultString(threadFuncResult, &errstr);
            std::cerr << "DecodeCounterData Thread failed with error " << errstr << std::endl;
            return 1;
        }
        return 0;
    };

    const size_t NUM_OF_ITERATIONS = 100000;
    cudaEvent_t evStart, evEnd;
    RUNTIME_API_CALL(cudaEventCreate(&evStart));
    RUNTIME_API_CALL(cudaEventCreate(&evEnd));
    printMark("workload_start");
    RUNTIME_API_CALL(cudaEventRecord(evStart));
    for (size_t ii = 0; ii < NUM_OF_ITERATIONS; ++ii)
    {
        cudaError_t result = vectorWorkLoad.LaunchKernel();
        if (result != cudaSuccess)
        {
            std::cerr << "Kernel launch failed " << cudaGetErrorString(result) << std::endl;
            return joinDecodeThread();
        }
    }
    RUNTIME_API_CALL(cudaEventRecord(evEnd));
    cudaError_t errResult = cudaDeviceSynchronize();
    if (errResult != cudaSuccess)
    {
        std::cerr << "DeviceSync Failed " << cudaGetErrorString(errResult) << std::endl;
        return joinDecodeThread();
    }
    printMark("workload_end");
    {
        float ms = 0;
        RUNTIME_API_CALL(cudaEventElapsedTime(&ms, evStart, evEnd));
        printf("LOOP_GPU_MS %.3f ITER %zu PER_LAUNCH_US %.3f\n", ms, NUM_OF_ITERATIONS, 1000.0 * ms / NUM_OF_ITERATIONS);
        fflush(stdout);
    }

    CUPTI_API_CALL(cuptiPmSamplingTarget.StopPmSampling());
    printMark("pm_stop");
    joinDecodeThread();

    pmSamplingHost.PrintSampleRanges();
    printMark("print_done");

    if (args.exportPerfettoTrace)
    {
        pmSamplingHost.ExportPerfettoTrace(args.perfettoFileName.c_str());
    }

    CUPTI_API_CALL(cuptiPmSamplingTarget.DisablePmSampling());

    cuptiPmSamplingTarget.TearDown();
    pmSamplingHost.TearDown();
    vectorWorkLoad.TearDown();

    return 0;
}

int main(int argc, char *argv[])
{
    return runQueryOrCollection(argc, argv, PmSamplingCollection);
}
