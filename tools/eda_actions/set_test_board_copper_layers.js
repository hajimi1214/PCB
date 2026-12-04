// Set one registered test Board to four copper layers and verify invariant design inventories.
const args=__CLI__.args||{};
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const ensureBoardIdentity=async()=>{
  await guard();
  const project=await api.dmt_Project.getCurrentProjectInfo();
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(project?.uuid!==args.expected_project_uuid||focus?.uuid!==args.pcb_uuid||
      focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
    throw new Error("Project or target PCB focus changed");
  const boards=await api.dmt_Board.getAllBoardsInfo();
  const matches=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===args.pcb_uuid):[];
  if(matches.length!==1||!matches[0].schematic?.uuid)
    throw new Error("Target PCB is not uniquely associated with a Board and schematic");
};
const inventorySignature=snapshot=>({
  nets:[...snapshot.nets].sort(),
  components:snapshot.components.map(component=>({id:component.id,designator:component.designator,
    device:component.device,footprint:component.footprint,locked:component.locked,
    pads:component.pads.map(pad=>({id:pad.id,number:pad.number,net:pad.net,layer:pad.layer}))})),
  geometry:snapshot.visual_geometry,
  outline_ids:snapshot.outline_primitive_ids
});
try{
  if(!/^[0-9a-f]{64}$/.test(args.expected_source_sha256||"")||
      !/^[0-9a-f]{32}$/.test(args.attempt_id||""))
    return fail("rejected","Four-layer conversion requires the exact target baseline and attempt ID");
  for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
    ["dmt_Board","getAllBoardsInfo"],["pcb_Layer","getAllLayers"],
    ["pcb_Layer","getTheNumberOfCopperLayers"],["pcb_Layer","setTheNumberOfCopperLayers"],
    ["pcb_Document","beginCommandGroup"],["pcb_Document","commitCommandGroup"],["pcb_Document","rollbackCommandGroup"]])
    if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
  await ensureBoardIdentity();
  const before=await capture();await ensureBoardIdentity();
  if(before.semantic_source_sha256!==args.expected_source_sha256)
    return fail("rejected","Target PCB source changed before copper-layer conversion");
  const layerCount=await api.pcb_Layer.getTheNumberOfCopperLayers();await ensureBoardIdentity();
  if(layerCount===4)return {ok:true,status:"already_four_layers",pcb_uuid:args.pcb_uuid,
    source_sha256_before:before.semantic_source_sha256,source_sha256_after:before.semantic_source_sha256,
    copper_layer_count:4,write_performed:false,inventories_stable:true};
  if(layerCount!==2)return fail("rejected","Only the exact default two-layer test Board may be promoted to four copper layers",
    {copper_layer_count:layerCount});
  const beforeLayers=await api.pcb_Layer.getAllLayers();await ensureBoardIdentity();
  if(!Array.isArray(beforeLayers))return fail("incomplete","Native layer inventory is unavailable before conversion");
  const group=await api.pcb_Document.beginCommandGroup();await ensureBoardIdentity();
  const groupId=group?.groupId??group?.id;
  if(!groupId)return fail("rejected","EDA did not open a native conversion command group");
  let committed=false;
  try{
    const setResult=await api.pcb_Layer.setTheNumberOfCopperLayers(4);await ensureBoardIdentity();
    if(setResult!==true)throw new Error("EDA did not confirm four copper layers");
    const layers=await api.pcb_Layer.getAllLayers();await ensureBoardIdentity();
    const targetCount=await api.pcb_Layer.getTheNumberOfCopperLayers();await ensureBoardIdentity();
    const enabledSignal=Array.isArray(layers)?layers.filter(layer=>layer?.type==="SIGNAL"&&layer.layerStatus!==0):[];
    const inner=[15,16].map(id=>layers?.find(layer=>layer?.id===id));
    const priorEnabledIds=beforeLayers.filter(layer=>layer?.type==="SIGNAL"&&layer.layerStatus!==0).map(layer=>layer.id);
    const enabledIds=enabledSignal.map(layer=>layer.id);
    const addedEnabledIds=enabledIds.filter(id=>!priorEnabledIds.includes(id)).sort((left,right)=>left-right);
    if(targetCount!==4||enabledSignal.length!==4||inner.some(layer=>!layer||layer.type!=="SIGNAL"||layer.layerStatus===0))
      throw new Error("Native layer readback did not verify exactly four enabled SIGNAL copper layers");
    if(JSON.stringify(addedEnabledIds)!==JSON.stringify([15,16]))
      throw new Error("Unexpected signal layers were enabled during four-layer promotion");
    const after=await capture();await ensureBoardIdentity();
    const inventoriesStable=JSON.stringify(inventorySignature(before))===JSON.stringify(inventorySignature(after));
    if(!inventoriesStable)
      throw new Error("Copper-layer conversion changed component, pad/net, track, via, pour, outline, or net inventories");
    if(await api.pcb_Document.commitCommandGroup(groupId)!==true)
      throw new Error("EDA did not commit the verified copper-layer conversion");
    committed=true;
    const finalLayers=await api.pcb_Layer.getAllLayers();await ensureBoardIdentity();
    const finalCount=await api.pcb_Layer.getTheNumberOfCopperLayers();await ensureBoardIdentity();
    const finalEnabled=Array.isArray(finalLayers)?finalLayers.filter(layer=>layer?.type==="SIGNAL"&&layer.layerStatus!==0):[];
    if(finalCount!==4||finalEnabled.length!==4)
      throw new Error("Copper-layer conversion changed during final verification");
    const final=await capture();await ensureBoardIdentity();
    if(JSON.stringify(inventorySignature(before))!==JSON.stringify(inventorySignature(final)))
      throw new Error("PCB component or geometry inventory changed after conversion commit");
    return {ok:true,status:"four_copper_layers_set",pcb_uuid:args.pcb_uuid,
      source_sha256_before:before.semantic_source_sha256,source_sha256_after:final.semantic_source_sha256,
      copper_layer_count:finalCount,enabled_signal_layers:finalEnabled.map(layer=>layer.id),
      new_layer_ids:inner.map(layer=>layer.id),write_performed:true,inventories_stable:true,
      command_group_id:groupId,stackup_physical_properties_verified:false,
      limitation:"Copper-layer count and design inventories were verified. Manufacturer-specific materials, dielectric thicknesses, copper weights, impedance and board-house stackup are not established by this operation."};
  }catch(error){
    if(!committed){
      const rollback=await api.pcb_Document.rollbackCommandGroup(groupId);
      if(rollback!==true)return fail("recovery_required",String(error?.message??error),
        {rollback_verified:false,command_group_id:groupId});
      const restored=await capture();await ensureBoardIdentity();
      const restoredLayers=await api.pcb_Layer.getAllLayers();await ensureBoardIdentity();
      const restoredCount=await api.pcb_Layer.getTheNumberOfCopperLayers();await ensureBoardIdentity();
      const restoredEnabled=Array.isArray(restoredLayers)?restoredLayers.filter(layer=>layer?.type==="SIGNAL"&&layer.layerStatus!==0):[];
      const rollbackVerified=restoredCount===layerCount&&restoredEnabled.length===layerCount&&
        JSON.stringify(inventorySignature(before))===JSON.stringify(inventorySignature(restored));
      return fail(rollbackVerified?"rejected":"recovery_required",String(error?.message??error),
        {rollback_verified:rollbackVerified,command_group_id:groupId});
    }
    return fail("recovery_required",String(error?.message??error),
      {write_committed:true,command_group_id:groupId});
  }
}catch(error){return fail("unavailable",String(error?.message??error));}
