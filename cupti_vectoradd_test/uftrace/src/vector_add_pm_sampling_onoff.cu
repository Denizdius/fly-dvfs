/* Vector add with CUPTI PM sampling toggled 5 s on / 5 s off during the 100000-launch workload.
 * Same sampler settings as vector_add_pm_sampling.cu: 250 ms interval, 64 MiB buffer,
 * maxSamples 128, 20 ms decode poll. Off = Stop, join decode thread, Disable.
 * On = Enable, SetConfig, CounterDataImageInitialize, Start, decode thread.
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

    bool samplingOn = true;
    timespec tnow;
    clock_gettime(CLOCK_MONOTONIC, &tnow);
    double nextToggle = tnow.tv_sec + 1e-9 * tnow.tv_nsec + 5.0;
    for (size_t ii = 0; ii < NUM_OF_ITERATIONS; ++ii)
    {
        clock_gettime(CLOCK_MONOTONIC, &tnow);
        if (tnow.tv_sec + 1e-9 * tnow.tv_nsec >= nextToggle) {
            nextToggle += 5.0;
            if (samplingOn) {
                printMark("pm_off_req");
                CUPTI_API_CALL(cuptiPmSamplingTarget.StopPmSampling());
                if (joinDecodeThread()) return 1;
                CUPTI_API_CALL(cuptiPmSamplingTarget.DisablePmSampling());
                printMark("pm_off");
            } else {
                printMark("pm_on_req");
                CUPTI_API_CALL(cuptiPmSamplingTarget.EnablePmSampling(args.deviceIndex));
                {
                    CUptiResult st = cuptiPmSamplingTarget.SetConfigRaw(configImage, args.hardwareBufferSize, args.samplingInterval, args.triggerMode);
                    if (st != CUPTI_SUCCESS) {
                        const char* errstr = nullptr;
                        cuptiGetResultString(st, &errstr);
                        std::cerr << "SetConfig on re-enable failed " << (errstr ? errstr : "?") << std::endl;
                        return 1;
                    }
                }
                CUPTI_API_CALL(cuptiPmSamplingTarget.CreateCounterDataImage(args.maxSamples, args.metrics, counterDataImage));
                CUPTI_API_CALL(cuptiPmSamplingTarget.StartPmSampling());
                stopDecodeThread = false;
                decodeThread = std::thread(DecodeCounterData, std::ref(counterDataImage), std::ref(args.metrics), std::ref(cuptiPmSamplingTarget), std::ref(pmSamplingHost), std::ref(threadFuncResult));
                printMark("pm_on");
            }
            samplingOn = !samplingOn;
        }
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

    // If the last window left sampling off, re-enable so the final Disable is valid.
    if (samplingOn) {
        CUPTI_API_CALL(cuptiPmSamplingTarget.StopPmSampling());
        printMark("pm_stop");
        joinDecodeThread();
    } else {
        CUPTI_API_CALL(cuptiPmSamplingTarget.EnablePmSampling(args.deviceIndex));
        printMark("pm_stop_already_off");
    }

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
