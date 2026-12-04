// Copy the board outline from one exact registered test-copy source into one empty derived Board.
const args=__CLI__.args||{};
const sourcePcbUuid=args.source_pcb_uuid;
const targetPcbUuid=args.pcb_uuid;
const sourceSchematicUuid=args.source_schematic_uuid;
const targetSchematicUuid=args.target_schematic_uuid;
const stableOutlineJson=value=>JSON.stringify(value,(key,item)=>{
  if(item&&typeof item==="object"&&!Array.isArray(item))return Object.keys(item).sort().reduce((out,name)=>{
    out[name]=item[name];return out;
  },{});
  return item;
});
const parsePolygonSource=source=>{
  if(!Array.isArray(source)||source.length<5||source.length>10000||
      !Number.isFinite(source[0])||!Number.isFinite(source[1]))return null;
  const segments=[];let current=[source[0],source[1]],index=2;
  while(index<source.length){
    const kind=source[index++];
    if(kind==="L"){
      let lineCount=0;
      while(index<source.length&&typeof source[index]==="number"){
        const end=[source[index],source[index+1]];index+=2;
        if(!end.every(Number.isFinite))return null;
        segments.push({kind,start:current,end});current=end;lineCount++;
      }
      if(lineCount===0)return null;
    }else if(kind==="ARC"){
      const angle=source[index++],end=[source[index],source[index+1]];index+=2;
      if(!Number.isFinite(angle)||!end.every(Number.isFinite))return null;
      segments.push({kind,angle,start:current,end});current=end;
    }else return null;
  }
  const equalPoint=(left,right)=>Math.abs(left[0]-right[0])<1e-5&&Math.abs(left[1]-right[1])<1e-5;
  if(segments.length<3||!equalPoint(current,segments[0].start))return null;
  return segments;
};
const segmentValue=segment=>segment.kind==="L"?
  ["L",Math.round(segment.end[0]*1000)/1000,Math.round(segment.end[1]*1000)/1000]:
  ["ARC",Math.round(segment.angle*1000)/1000,Math.round(segment.end[0]*1000)/1000,Math.round(segment.end[1]*1000)/1000];
const canonicalPolygon=segments=>{
  const candidates=[];
  for(let start=0;start<segments.length;start++){
    const forward=Array.from({length:segments.length},(_,offset)=>segmentValue(segments[(start+offset)%segments.length]));
    candidates.push(JSON.stringify(forward));
    const reverse=[];
    for(let offset=0;offset<segments.length;offset++){
      const segment=segments[(start-offset-1+segments.length)%segments.length];
      const reversed={kind:segment.kind,angle:segment.kind==="ARC"?-segment.angle:undefined,
        start:segment.end,end:segment.start};
      reverse.push(segmentValue(reversed));
    }
    candidates.push(JSON.stringify(reverse));
  }
  candidates.sort();return candidates[0];
};
const captureFor=async pcbUuid=>{
  args.pcb_uuid=pcbUuid;
  return await capture();
};
const openPcb=async pcbUuid=>{
  const tab=await api.dmt_EditorControl.openDocument(pcbUuid);
  if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
      await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
    throw new Error("Exact test PCB could not be activated");
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(focus?.uuid!==pcbUuid||focus?.parentProjectUuid!==args.expected_project_uuid||focus?.documentType!==3)
    throw new Error("Focused document differs from the requested test PCB");
};
try{
  let outlineDiagnostic={};
  if(!sourcePcbUuid||!targetPcbUuid||!sourceSchematicUuid||!targetSchematicUuid||
      sourcePcbUuid===targetPcbUuid||sourceSchematicUuid===targetSchematicUuid||
      !/^[0-9a-f]{64}$/.test(args.expected_target_source_sha256||"")||
      !/^[0-9a-f]{32}$/.test(args.attempt_id||""))
    return fail("rejected","Exact source/target Board identities, target baseline, and attempt ID are required");
  for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_Board","getAllBoardsInfo"],
    ["dmt_SelectControl","getCurrentDocumentInfo"],["dmt_EditorControl","openDocument"],
    ["dmt_EditorControl","activateDocument"],["dmt_EditorControl","waitForDocumentReady"],
    ["pcb_Document","beginCommandGroup"],["pcb_PrimitivePolyline","create"],
    ["pcb_MathPolygon","createPolygon"],["pcb_Document","commitCommandGroup"],
    ["pcb_Document","rollbackCommandGroup"]])
    if(typeof api?.[group]?.[method]!=="function")return fail("unsupported",`${group}.${method} is absent`);
  const project=await api.dmt_Project.getCurrentProjectInfo();
  if(project?.uuid!==args.expected_project_uuid)return fail("target_mismatch","Current project differs from the exact registered test copy");
  const boards=await api.dmt_Board.getAllBoardsInfo();
  const sourceBoards=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.pcb?.uuid===sourcePcbUuid&&board?.schematic?.uuid===sourceSchematicUuid):[];
  const targetBoards=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.pcb?.uuid===targetPcbUuid&&board?.schematic?.uuid===targetSchematicUuid):[];
  if(sourceBoards.length!==1||targetBoards.length!==1)
    return fail("target_mismatch","The exact source/target test Board associations are not unique and live");

  await openPcb(sourcePcbUuid);
  const sourceState=await captureFor(sourcePcbUuid);
  const sourceOutlines=sourceState.board_outline_geometry;
  if(!Array.isArray(sourceOutlines)||sourceOutlines.length!==1||
      !Array.isArray(sourceOutlines[0].polygon_source)||sourceOutlines[0].polygon_source.length>10000||
      !Number.isFinite(sourceOutlines[0].line_width))
    return fail("unsupported","Source test PCB does not have one readable bounded native board outline");
  const sourceOutline=sourceOutlines[0];
  const sourceOutlineSha=await hash(stableOutlineJson(sourceOutline));

  await openPcb(targetPcbUuid);
  const targetBefore=await captureFor(targetPcbUuid);
  args.pcb_uuid=targetPcbUuid;
  if(targetBefore.semantic_source_sha256!==args.expected_target_source_sha256)
    return fail("rejected","Derived target PCB changed before board-outline copy");
  if(targetBefore.components.length===0||targetBefore.visual_geometry?.track_count!==0||
      targetBefore.visual_geometry?.via_count!==0||targetBefore.visual_geometry?.pour_outline_count!==0||
      targetBefore.outline_primitive_ids?.length!==0)
    return fail("rejected","Board-outline copy requires an imported component-only target PCB");
  const initialComponents=stableOutlineJson(targetBefore.components);
  const initialNets=stableOutlineJson(targetBefore.nets);
  const initialPads=stableOutlineJson(targetBefore.components.map(component=>({id:component.id,designator:component.designator,
    device:component.device,footprint:component.footprint,pads:component.pads})));
  const group=await api.pcb_Document.beginCommandGroup();await guard();
  const groupId=group?.groupId??group?.id;
  if(!groupId)return fail("rejected","EDA did not begin an outline-copy command group");
  try{
    const polygon=api.pcb_MathPolygon.createPolygon(sourceOutline.polygon_source);
    if(!polygon)throw new Error("EDA rejected the copied board-outline polygon");
    const created=await api.pcb_PrimitivePolyline.create("",11,polygon,sourceOutline.line_width,false);
    if(!created||created.getState_PrimitiveId?.()===undefined)throw new Error("EDA did not return a new board-outline identity");
    await guard();
    const targetAfter=await captureFor(targetPcbUuid);
    if(targetAfter.components.length!==targetBefore.components.length||
        stableOutlineJson(targetAfter.components)!==initialComponents||
        stableOutlineJson(targetAfter.nets)!==initialNets||
        stableOutlineJson(targetAfter.components.map(component=>({id:component.id,designator:component.designator,
          device:component.device,footprint:component.footprint,pads:component.pads})))!==initialPads||
        targetAfter.visual_geometry?.track_count!==0||targetAfter.visual_geometry?.via_count!==0||
        targetAfter.visual_geometry?.pour_outline_count!==0||targetAfter.outline_primitive_ids?.length!==1||
        targetAfter.outline_primitive_ids[0]!==created.getState_PrimitiveId())
      throw new Error("Outline-copy readback changed component/pad/net inventory or returned unexpected geometry");
    const copiedOutline=targetAfter.board_outline_geometry?.[0];
    const sourceSegments=parsePolygonSource(sourceOutline.polygon_source);
    const copiedSegments=parsePolygonSource(copiedOutline?.polygon_source);
    const polygonMatch=!!copiedSegments&&!!sourceSegments&&canonicalPolygon(copiedSegments)===canonicalPolygon(sourceSegments);
    const lineWidthMatch=Number.isFinite(copiedOutline?.line_width)&&
      Math.abs(copiedOutline.line_width-sourceOutline.line_width)<=1e-6;
    outlineDiagnostic={source_outline_sha256:sourceOutlineSha,
      source_polygon_source_sha256:await hash(stableOutlineJson(sourceOutline.polygon_source)),
      target_polygon_source_sha256:Array.isArray(copiedOutline?.polygon_source)?
        await hash(stableOutlineJson(copiedOutline.polygon_source)):null,
      source_polygon_token_count:sourceOutline.polygon_source.length,
      target_polygon_token_count:copiedOutline?.polygon_source?.length??null,
      source_parsed_segment_count:sourceSegments?.length??null,
      target_parsed_segment_count:copiedSegments?.length??null,
      polygon_match:polygonMatch,line_width_source:sourceOutline.line_width,
      line_width_target:copiedOutline?.line_width??null,line_width_match:lineWidthMatch};
    if(!polygonMatch||!lineWidthMatch)
      throw new Error("Copied board outline differs from the verified source polygon/width");
    if(await api.pcb_Document.commitCommandGroup(groupId)!==true)
      throw new Error("EDA did not commit the outline-copy command group");
    return {ok:true,status:"completed",attempt_id:args.attempt_id,project_uuid:project.uuid,
      source_pcb_uuid:sourcePcbUuid,target_pcb_uuid:targetPcbUuid,target_outline_primitive_id:created.getState_PrimitiveId(),
      source_outline_sha256:sourceOutlineSha,source_outline_segment_count:sourceOutline.polygon_source.length,
      outline_width:sourceOutline.line_width,target_source_sha256_before:targetBefore.semantic_source_sha256,
      target_source_sha256_after:targetAfter.semantic_source_sha256,
      component_count:targetAfter.components.length,net_count:targetAfter.nets.length,
      physical_pad_net_inventory_preserved:true,tracks_preserved:0,vias_preserved:0,pours_preserved:0,
      copied_outline_readback_verified:true,source_geometry_modified:false,
      limitation:"The profile matches the registered source-board outline; it does not establish new mechanical approval, clearances, DRC or manufacturability."};
  }catch(error){
    const rollback=await api.pcb_Document.rollbackCommandGroup(groupId);
    if(rollback!==true)return fail("recovery_required",String(error?.message??error),
      {attempt_id:args.attempt_id,command_group_id:groupId,rollback_verified:false});
    const restored=await captureFor(targetPcbUuid);await guard();
    const rollbackVerified=restored.semantic_source_sha256===targetBefore.semantic_source_sha256&&
      restored.outline_primitive_ids?.length===0&&stableOutlineJson(restored.components)===initialComponents&&
      stableOutlineJson(restored.nets)===initialNets;
    return fail(rollbackVerified?"rejected":"recovery_required",String(error?.message??error),
      {attempt_id:args.attempt_id,command_group_id:groupId,rollback_verified:rollbackVerified,...outlineDiagnostic});
  }
}catch(error){return fail("unavailable",String(error?.message??error),{attempt_id:args.attempt_id});}
