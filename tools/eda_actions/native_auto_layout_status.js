// Read status for one exact native auto-layout job and its exact target PCB.
try {
  if(typeof a.job_id!=="string"||!a.job_id||a.job_id.length>256||
      !/^[0-9a-f]{64}$/.test(a.expected_source_sha256||""))
    return fail("rejected","Auto-layout status requires an exact job ID and source digest");
  need("pcb_Document","getAutoJobStatus");need("pcb_Document","getAutoJobLog");
  await guard();
  const status=await api.pcb_Document.getAutoJobStatus(a.job_id);await guard();
  if(!status||status.jobId!==a.job_id||!(["queued","running","completed","canceled","failed"].includes(status.state))||
      !Number.isInteger(status.progress)||status.progress<0||status.progress>100)
    return fail("unavailable","Native auto-layout job status is absent or malformed");
  const logs=await api.pcb_Document.getAutoJobLog(a.job_id);await guard();
  if(!logs||!Array.isArray(logs.logs))return fail("incomplete","Native auto-layout logs are malformed");
  const sourceValue=await source();
  const result={ok:true,status:"observed",job_id:a.job_id,job_state:status.state,
    progress_percent:status.progress,partial:status.partial??null,error:status.error??null,
    log_entry_count:logs.logs.length,source_sha256:await semanticSourceHash(sourceValue),
    source_changed:(await semanticSourceHash(sourceValue))!==a.expected_source_sha256,
    terminal:["completed","canceled","failed"].includes(status.state)};
  if(!result.terminal)return result;
  const snapshot=await capture();
  if(snapshot.semantic_source_sha256!==result.source_sha256)
    return fail("target_mismatch","Target PCB changed while reading terminal auto-layout geometry");
  result.component_count=snapshot.components.length;
  result.net_count=snapshot.nets.length;
  result.layers=snapshot.layers;
  result.outline_primitive_ids=snapshot.outline_primitive_ids;
  result.visual_geometry=snapshot.visual_geometry;
  result.component_poses=snapshot.components.map(component=>({id:component.id,designator:component.designator,
    x:component.x,y:component.y,rotation:component.rotation,layer:component.layer,
    device:component.device,footprint:component.footprint,
    pads:component.pads.map(pad=>({id:pad.id,number:pad.number,net:pad.net,layer:pad.layer}))}));
  await guard();
  return result;
} catch(error) {
  return fail("unavailable",String(error?.message??error));
}
