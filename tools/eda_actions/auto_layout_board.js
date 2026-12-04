// Run only the native JLCEDA PCB auto-layout command on one registered test-copy target.
const boardIdentity = async () => {
  const project = await api.dmt_Project.getCurrentProjectInfo();
  const focus = await api.dmt_SelectControl.getCurrentDocumentInfo();
  if (project?.uuid !== a.expected_project_uuid || focus?.uuid !== a.pcb_uuid ||
      focus?.parentProjectUuid !== project.uuid || focus?.documentType !== 3)
    throw new Error("Project or PCB focus changed");
  const boards = await api.dmt_Board.getAllBoardsInfo();
  const matches = Array.isArray(boards) ? boards.filter(board => board?.parentProjectUuid === project.uuid &&
    board?.pcb?.uuid === a.pcb_uuid) : [];
  if (matches.length !== 1 || !matches[0].schematic?.uuid)
    throw new Error("Target PCB is not uniquely linked to a Board and schematic");
  return matches[0];
};
const inventory = async () => {
  await boardIdentity();
  const snapshot = await capture();
  await boardIdentity();
  return snapshot;
};
const componentIdentity = component => ({id:component.id,designator:component.designator,
  device:component.device,footprint:component.footprint,locked:component.locked,
  pads:component.pads.map(pad=>({id:pad.id,number:pad.number,net:pad.net,layer:pad.layer}))
    .sort((left,right)=>String(left.id).localeCompare(String(right.id)))});
try {
  if (typeof a.expected_source_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(a.expected_source_sha256) ||
      typeof a.attempt_id !== "string" || !/^[0-9a-f]{32}$/.test(a.attempt_id))
    return fail("rejected","Auto-layout requires an exact source digest and attempt ID");
  need("pcb_Document","autoLayout");
  const before = await inventory();
  if (before.semantic_source_sha256 !== a.expected_source_sha256)
    return fail("rejected","PCB changed after the auto-layout attempt was prepared");
  if (!Array.isArray(before.components) || before.components.length === 0)
    return fail("rejected","Auto-layout requires schematic-derived PCB components");
  const beforeComponents = before.components.map(componentIdentity)
    .sort((left,right)=>String(left.id).localeCompare(String(right.id)));
  const beforeNets = [...before.nets].sort();
  const beforeLayers = before.layers;
  const beforeGeometry = before.visual_geometry;
  let nativeResult;
  try {
    await boardIdentity();
    nativeResult = await api.pcb_Document.autoLayout();
    await boardIdentity();
  } catch (error) {
    return fail("partial","Native auto-layout returned an ambiguous outcome; inspect the target before retrying",
      {attempt_id:a.attempt_id,error_name:error?.name ?? null});
  }
  const after = await inventory();
  if (!nativeResult || typeof nativeResult !== "object" ||
      typeof nativeResult.success !== "boolean" ||
      !Number.isInteger(nativeResult.totalComponentsCount) ||
      !Number.isInteger(nativeResult.successComponentsCount) ||
      !Array.isArray(nativeResult.failedComponents))
    return fail("incomplete","EDA returned an unsupported native auto-layout result schema",
      {attempt_id:a.attempt_id,source_sha256_after:after.semantic_source_sha256});
  const afterComponents = after.components.map(componentIdentity)
    .sort((left,right)=>String(left.id).localeCompare(String(right.id)));
  const sameObjectInventory = JSON.stringify(beforeComponents) === JSON.stringify(afterComponents) &&
    JSON.stringify(beforeNets) === JSON.stringify([...after.nets].sort()) &&
    JSON.stringify(beforeLayers) === JSON.stringify(after.layers) &&
    JSON.stringify(beforeGeometry) === JSON.stringify(after.visual_geometry);
  const resultCountsMatch = nativeResult.successComponentsCount === before.components.length &&
    nativeResult.failedComponents.length === 0 &&
    (nativeResult.totalComponentsCount === 0 || nativeResult.totalComponentsCount === before.components.length);
  let movedComponents = 0;
  const afterById = new Map(after.components.map(component=>[component.id,component]));
  for (const component of before.components) {
    const current = afterById.get(component.id);
    if (current && (current.x !== component.x || current.y !== component.y ||
        current.rotation !== component.rotation || current.layer !== component.layer)) movedComponents++;
  }
  if (!sameObjectInventory || !resultCountsMatch || after.components.length !== before.components.length)
    return fail("partial","Native auto-layout failed object-identity, net/layer, geometry, or count readback",
      {attempt_id:a.attempt_id,native_success:nativeResult.success,
       native_total_components:nativeResult.totalComponentsCount,
       native_success_components:nativeResult.successComponentsCount,
       native_failed_components:nativeResult.failedComponents.length,
       moved_components:movedComponents,source_sha256_after:after.semantic_source_sha256});
  return {ok:nativeResult.success===true && nativeResult.failedComponents.length===0,
    status:nativeResult.success===true && nativeResult.failedComponents.length===0?"completed":"partial",
    attempt_id:a.attempt_id,project_uuid:a.expected_project_uuid,pcb_uuid:a.pcb_uuid,
    source_sha256_before:before.semantic_source_sha256,source_sha256_after:after.semantic_source_sha256,
    total_components:before.components.length,reported_total_components:nativeResult.totalComponentsCount,
    success_components:nativeResult.successComponentsCount,
    total_component_count_reported_as_zero:nativeResult.totalComponentsCount===0,
    failed_components:nativeResult.failedComponents,moved_components:movedComponents,
    native_duration_ms:Number.isFinite(nativeResult.duration)?nativeResult.duration:null,
    electrical_inventory_stable:true,net_inventory_stable:true,layer_inventory_stable:true,
    track_count:after.visual_geometry?.track_count??null,via_count:after.visual_geometry?.via_count??null,
    outline_ids:after.outline_primitive_ids,
    limitation:"This is the EDA-native component auto-layout result. It does not establish placement legality, board outline, DRC, routability, electrical equivalence, manufacturability or functional performance."};
} catch (error) {
  return fail("rejected",String(error?.message ?? error),{attempt_id:a.attempt_id});
}
