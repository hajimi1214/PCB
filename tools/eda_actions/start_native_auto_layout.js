// Start the official asynchronous JLCEDA auto-layout job on one exact registered target PCB.
try {
  if (!/^[0-9a-f]{64}$/.test(a.expected_source_sha256||"") || !/^[0-9a-f]{32}$/.test(a.attempt_id||""))
    return fail("rejected","Auto-layout requires an exact source digest and attempt ID");
  need("pcb_Document","startAutoLayout");
  const before=await capture();
  if(before.semantic_source_sha256!==a.expected_source_sha256)
    return fail("rejected","PCB changed after the auto-layout attempt was prepared");
  if(!Array.isArray(before.components)||before.components.length===0)
    return fail("rejected","Native auto-layout requires imported PCB components");
  await guard();
  const handle=await api.pcb_Document.startAutoLayout();
  await guard();
  if(!handle||typeof handle.jobId!=="string"||!handle.jobId)
    return fail("incomplete","Native auto-layout did not return a verified job ID",{attempt_id:a.attempt_id});
  const afterStart=await source();
  return {ok:true,status:"started",attempt_id:a.attempt_id,job_id:handle.jobId,
    pcb_uuid:a.pcb_uuid,project_uuid:a.expected_project_uuid,
    baseline_semantic_source_sha256:a.expected_source_sha256,
    source_sha256_after_start:await semanticSourceHash(afterStart),
    component_count:before.components.length,net_count:before.nets.length,
    limitation:"A queued job handle is not a layout result. Poll native job status and verify component poses and design inventories after termination."};
} catch(error) {
  return fail("rejected",String(error?.message??error),{attempt_id:a.attempt_id});
}
