// grokbot: enumerate CUPTI PM-sampling metrics on the local GPU and validate candidates.
// usage: cupti_pm_enum OUTPREFIX [candidate ...]
#include <cuda.h>
#include <cupti_profiler_target.h>
#include <cupti_profiler_host.h>
#include <cupti_pmsampling.h>
#include <cupti_target.h>
#include <cstdio>
#include <string>
#include <vector>
static const char* err(CUptiResult r){const char* s=nullptr;cuptiGetResultString(r,&s);return s?s:"?";}
#define C(x) do{CUptiResult r_=(x); if(r_!=CUPTI_SUCCESS){fprintf(stderr,"%s -> %s\n",#x,err(r_));return 1;}}while(0)
int main(int argc,char**argv){
  if(argc<2){fprintf(stderr,"usage\n");return 2;}
  std::string pre=argv[1];
  cuInit(0); CUdevice d; cuDeviceGet(&d,0); CUcontext ctx; cuDevicePrimaryCtxRetain(&ctx,d); cuCtxSetCurrent(ctx);
  CUpti_Profiler_Initialize_Params pi{CUpti_Profiler_Initialize_Params_STRUCT_SIZE}; C(cuptiProfilerInitialize(&pi));
  CUpti_Device_GetChipName_Params cn{CUpti_Device_GetChipName_Params_STRUCT_SIZE}; cn.deviceIndex=0; C(cuptiDeviceGetChipName(&cn));
  std::string chip=cn.pChipName;
  CUpti_PmSampling_GetCounterAvailability_Params av{CUpti_PmSampling_GetCounterAvailability_Params_STRUCT_SIZE}; av.deviceIndex=0;
  C(cuptiPmSamplingGetCounterAvailability(&av)); std::vector<uint8_t> img(av.counterAvailabilityImageSize); av.pCounterAvailabilityImage=img.data(); C(cuptiPmSamplingGetCounterAvailability(&av));
  auto mkhost=[&](CUpti_Profiler_Host_Object**h)->CUptiResult{CUpti_Profiler_Host_Initialize_Params hi{CUpti_Profiler_Host_Initialize_Params_STRUCT_SIZE};
    hi.profilerType=CUPTI_PROFILER_TYPE_PM_SAMPLING; hi.pChipName=chip.c_str(); hi.pCounterAvailabilityImage=img.data(); CUptiResult r=cuptiProfilerHostInitialize(&hi); *h=hi.pHostObject; return r;};
  auto rmhost=[&](CUpti_Profiler_Host_Object*h){CUpti_Profiler_Host_Deinitialize_Params dd{CUpti_Profiler_Host_Deinitialize_Params_STRUCT_SIZE}; dd.pHostObject=h; cuptiProfilerHostDeinitialize(&dd);};
  CUpti_Profiler_Host_Object* h=nullptr; C(mkhost(&h));
  FILE* f=fopen((pre+"_base_metrics.txt").c_str(),"w");
  const char* tn[]={"counter","ratio","throughput"}; size_t total=0;
  for(int t=0;t<3;t++){CUpti_Profiler_Host_GetBaseMetrics_Params b{CUpti_Profiler_Host_GetBaseMetrics_Params_STRUCT_SIZE}; b.pHostObject=h; b.metricType=(CUpti_MetricType)t; C(cuptiProfilerHostGetBaseMetrics(&b));
    for(size_t i=0;i<b.numMetrics;i++) fprintf(f,"%s\t%s\n",tn[t],b.ppMetricNames[i]); total+=b.numMetrics;}
  fclose(f);
  CUpti_Profiler_Host_GetMaxNumHardwareMetricsPerPass_Params mx{CUpti_Profiler_Host_GetMaxNumHardwareMetricsPerPass_Params_STRUCT_SIZE};
  mx.profilerType=CUPTI_PROFILER_TYPE_PM_SAMPLING; mx.pChipName=chip.c_str(); mx.pCounterAvailabilityImage=img.data(); cuptiProfilerHostGetMaxNumHardwareMetricsPerPass(&mx);
  printf("chip %s base_metrics %zu max_hw_metrics_per_pass %zu\n",chip.c_str(),total,mx.maxMetricsPerPass);
  CUpti_Profiler_Host_GetSinglePassSets_Params sp{CUpti_Profiler_Host_GetSinglePassSets_Params_STRUCT_SIZE}; sp.pChipName=chip.c_str();
  if(cuptiProfilerHostGetSinglePassSets(&sp)==CUPTI_SUCCESS) printf("single_pass_sets_query ok\n");
  rmhost(h);
  for(int a=2;a<argc;a++){
    const char* m=argv[a]; std::vector<std::string> parts; {std::string cur; for(const char* c=m;*c;c++){if(*c=='+'){parts.push_back(cur);cur.clear();}else cur+=*c;} parts.push_back(cur);}
    std::vector<const char*> pp; for(auto& x:parts) pp.push_back(x.c_str());
    CUpti_Profiler_Host_Object* hh=nullptr; if(mkhost(&hh)!=CUPTI_SUCCESS){printf("%s\tHOSTFAIL\n",m);continue;}
    CUpti_Profiler_Host_GetMetricProperties_Params mp{CUpti_Profiler_Host_GetMetricProperties_Params_STRUCT_SIZE}; mp.pHostObject=hh; mp.pMetricName=pp[0];
    CUptiResult pr=cuptiProfilerHostGetMetricProperties(&mp);
    CUpti_Profiler_Host_ConfigAddMetrics_Params ad{CUpti_Profiler_Host_ConfigAddMetrics_Params_STRUCT_SIZE}; ad.pHostObject=hh; ad.ppMetricNames=pp.data(); ad.numMetrics=pp.size();
    CUptiResult ar=cuptiProfilerHostConfigAddMetrics(&ad); size_t passes=0;
    if(ar==CUPTI_SUCCESS){CUpti_Profiler_Host_GetConfigImageSize_Params s{CUpti_Profiler_Host_GetConfigImageSize_Params_STRUCT_SIZE}; s.pHostObject=hh; cuptiProfilerHostGetConfigImageSize(&s);
      std::vector<uint8_t> ci(s.configImageSize); CUpti_Profiler_Host_GetConfigImage_Params g{CUpti_Profiler_Host_GetConfigImage_Params_STRUCT_SIZE}; g.pHostObject=hh; g.pConfigImage=ci.data(); g.configImageSize=ci.size(); cuptiProfilerHostGetConfigImage(&g);
      CUpti_Profiler_Host_GetNumOfPasses_Params np{CUpti_Profiler_Host_GetNumOfPasses_Params_STRUCT_SIZE}; np.pConfigImage=ci.data(); np.configImageSize=ci.size(); cuptiProfilerHostGetNumOfPasses(&np); passes=np.numOfPasses;}
    printf("%s\tadd=%s\tpasses=%zu\tunit=%s\thw=%s\tdesc=%s\n",m,ar==CUPTI_SUCCESS?"OK":err(ar),passes,
      pr==CUPTI_SUCCESS&&mp.pDimUnit?mp.pDimUnit:"-",pr==CUPTI_SUCCESS&&mp.pHwUnit?mp.pHwUnit:"-",pr==CUPTI_SUCCESS&&mp.pDescription?mp.pDescription:err(pr));
    rmhost(hh);
  }
  return 0;
}
