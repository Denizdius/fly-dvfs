/* Native vector-add arm (no CUPTI). Kernel, NUM_OF_ELEMS, THREAD_PER_BLOCKS and
 * VectorLaunchWorkLoad are copied from NVIDIA CUPTI 13.2.1 samples/pm_sampling/pm_sampling.cu.
 * 100000 launches, then cudaDeviceSynchronize and the same result verification.
 * MARK / LOOP_GPU_MS prints match the PM sampling binaries for the power-overlay plots.
 * Built with -cudart shared.
 */
#include <iostream>
#include <vector>
#include <algorithm>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <cuda.h>
#include <cuda_runtime.h>
#define RUNTIME_API_CALL(apiFunctionCall) do { cudaError_t _status = apiFunctionCall; if (_status != cudaSuccess) { \
    std::cerr << "\n\nError: " << __FILE__ << ":" << __LINE__ << ": Function " << #apiFunctionCall << " failed with error(" \
    << _status << "): " << cudaGetErrorString(_status) << ".\n\n"; exit(EXIT_FAILURE); } } while (0)

static void printMark(const char* name)
{
    timespec ts, tr;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    clock_gettime(CLOCK_REALTIME, &tr);
    printf("MARK %s %lld %lld\n", name,
           (long long)ts.tv_sec * 1000000000LL + ts.tv_nsec,
           (long long)tr.tv_sec * 1000000000LL + tr.tv_nsec);
    fflush(stdout);
}

// Kernels
__global__
void vectorAdd(const int *pA, const int *pB, int *pC, int N)
{
    int i = blockDim.x * blockIdx.x + threadIdx.x;
    if (i < N) {
        pC[i] = pA[i] + pB[i];
    }
}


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
        // Free device memory.
        RUNTIME_API_CALL(cudaFree(pDeviceA));
        RUNTIME_API_CALL(cudaFree(pDeviceB));
        RUNTIME_API_CALL(cudaFree(pDeviceC));
    }

    void SetUp()
    {
        // Initialize input vectors
        InitializeVector(pHostA);
        InitializeVector(pHostB);
        std::fill(pHostC.begin(), pHostC.end(), 0);

        // Allocate vectors in device memory
        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceA, m_size));
        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceB, m_size));
        RUNTIME_API_CALL(cudaMalloc((void **)&pDeviceC, m_size));

        // Copy vectors from host memory to device memory
        RUNTIME_API_CALL(cudaMemcpy(pDeviceA, pHostA.data(), m_size, cudaMemcpyHostToDevice));
        RUNTIME_API_CALL(cudaMemcpy(pDeviceB, pHostB.data(), m_size, cudaMemcpyHostToDevice));
    }

    void TearDown()
    {
        // Kernel Launch Verification
        // Copy result from device memory to host memory
        // pHostC contains the result in host memory
        RUNTIME_API_CALL(cudaMemcpy(pHostC.data(), pDeviceC, m_size, cudaMemcpyDeviceToHost));

        // Verify result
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

int main()
{
    VectorLaunchWorkLoad vectorWorkLoad;
    vectorWorkLoad.SetUp();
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
            return 1;
        }
    }
    RUNTIME_API_CALL(cudaEventRecord(evEnd));
    RUNTIME_API_CALL(cudaDeviceSynchronize());
    printMark("workload_end");
    {
        float ms = 0;
        RUNTIME_API_CALL(cudaEventElapsedTime(&ms, evStart, evEnd));
        printf("LOOP_GPU_MS %.3f ITER %zu PER_LAUNCH_US %.3f\n", ms, NUM_OF_ITERATIONS, 1000.0 * ms / NUM_OF_ITERATIONS);
        fflush(stdout);
    }
    vectorWorkLoad.TearDown();
    return 0;
}
