// Delete only exact registered test Board/document identities after proving the source remains.
try{
  const a=__CLI__.args,api=typeof eda==="undefined"?null:eda;
  const fail=(status,reason)=>({ok:false,status,reason});
  const has=(g,m)=>typeof api?.[g]?.[m]==="function";
  for(const [g,m] of [["dmt_Project","getCurrentProjectInfo"],["dmt_Board","getAllBoardsInfo"],
    ["dmt_Pcb","getAllPcbsInfo"],["dmt_Schematic","getAllSchematicsInfo"],
    ["dmt_Board","deleteBoard"],["dmt_Pcb","deletePcb"],["dmt_Schematic","deleteSchematic"],
    ["dmt_Project","waitForReady"]])
    if(!has(g,m))return fail("unsupported",g+"."+m+" is absent");
  const project=await api.dmt_Project.getCurrentProjectInfo();
  if(project?.uuid!==a.expected_project_uuid)return fail("target_mismatch","Current project differs from the registered test copy");
  if(a.copy_pcb_uuid===a.source_pcb_uuid||a.copy_schematic_uuid===a.source_schematic_uuid)return fail("rejected","Copy Board must have distinct PCB and schematic identities");
  const before=await api.dmt_Board.getAllBoardsInfo();
  const beforePcbs=await api.dmt_Pcb.getAllPcbsInfo();
  const beforeSchematics=await api.dmt_Schematic.getAllSchematicsInfo();
  const additional=Array.isArray(a.additional_test_documents)?a.additional_test_documents:[];
  if(additional.length>16||additional.some(item=>!item||typeof item!="object"||
      typeof item.board_name!="string"||!item.board_name||typeof item.pcb_uuid!="string"||!item.pcb_uuid||
      typeof item.schematic_uuid!="string"||!item.schematic_uuid))
    return fail("rejected","Additional test-document identities are malformed or exceed the local limit");
  const extraPcbIds=new Set();
  const extraSchematicIds=new Set();
  for(const item of additional){
    if(item.pcb_uuid===a.source_pcb_uuid||item.pcb_uuid===a.copy_pcb_uuid||
       item.schematic_uuid===a.source_schematic_uuid||item.schematic_uuid===a.copy_schematic_uuid||
       extraPcbIds.has(item.pcb_uuid)||extraSchematicIds.has(item.schematic_uuid))
      return fail("rejected","Additional test-document identities are duplicated or overlap the registered source/copy");
    extraPcbIds.add(item.pcb_uuid);extraSchematicIds.add(item.schematic_uuid);
  }
  if(!Array.isArray(before)||!Array.isArray(beforePcbs)||!Array.isArray(beforeSchematics))
    return fail("unsupported","Project document inventory is incomplete before cleanup");
  const sources=Array.isArray(before)?before.filter(b=>b.parentProjectUuid===project.uuid&&b.pcb?.uuid===a.source_pcb_uuid&&b.schematic?.uuid===a.source_schematic_uuid):[];
  const copies=Array.isArray(before)?before.filter(b=>b.parentProjectUuid===project.uuid&&b.name===a.copy_board_name&&b.pcb?.uuid===a.copy_pcb_uuid&&b.schematic?.uuid===a.copy_schematic_uuid):[];
  if(sources.length!==1)return fail("target_mismatch","Original Board and its schematic/PCB are absent");
  if(copies.length>1)return fail("target_mismatch","Registered cloned Board identity is ambiguous");
  const extraBoards=[];
  for(const item of additional){
    const match=before.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===item.board_name&&
      board?.pcb?.uuid===item.pcb_uuid&&board?.schematic?.uuid===item.schematic_uuid);
    if(match.length>1)return fail("target_mismatch","An additional test Board identity is ambiguous");
    if(beforePcbs.filter(pcb=>pcb?.parentProjectUuid===project.uuid&&pcb?.uuid===item.pcb_uuid).length!==1||
       beforeSchematics.filter(schematic=>schematic?.parentProjectUuid===project.uuid&&schematic?.uuid===item.schematic_uuid).length!==1)
      return fail("target_mismatch","An additional test PCB/schematic document is absent or ambiguous");
    extraBoards.push(match[0]||null);
  }
  const boardsToDelete=[...(copies.length?[copies[0]]:[]),...extraBoards.filter(Boolean)];
  const seenBoardNames=new Set();
  for(const board of boardsToDelete){
    if(seenBoardNames.has(board.name))return fail("target_mismatch","Two test Board identities share one name");
    seenBoardNames.add(board.name);
  }
  for(const board of boardsToDelete)
    if(await api.dmt_Board.deleteBoard(board.name)!==true)
      return fail("partial","EDA did not confirm deletion of an exact test Board",{deleted_board_names:[...seenBoardNames]});
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)return fail("unavailable","Project tree did not settle after cleanup");
  const after=await api.dmt_Board.getAllBoardsInfo();
  let pcbs=await api.dmt_Pcb.getAllPcbsInfo();
  let schematics=await api.dmt_Schematic.getAllSchematicsInfo();
  if(!Array.isArray(after)||!Array.isArray(pcbs)||!Array.isArray(schematics))
    return fail("unsupported","Project document inventory is incomplete after cleanup");
  const testPcbIds=[a.copy_pcb_uuid,...additional.map(item=>item.pcb_uuid)];
  const testSchematicIds=[a.copy_schematic_uuid,...additional.map(item=>item.schematic_uuid)];
  if(after.some(board=>boardsToDelete.some(deleted=>board.name===deleted.name&&
      (board?.pcb?.uuid===deleted.pcb?.uuid||board?.schematic?.uuid===deleted.schematic?.uuid)))||
      !after.some(board=>board.pcb?.uuid===a.source_pcb_uuid&&board.schematic?.uuid===a.source_schematic_uuid))
    return fail("target_mismatch","Board cleanup verification failed; inspect the project tree");
  if(pcbs.some(item=>item.parentProjectUuid===project.uuid&&testPcbIds.includes(item.uuid)))
    for(const pcbId of testPcbIds){
      const remaining=pcbs.filter(item=>item.parentProjectUuid===project.uuid&&item.uuid===pcbId);
      if(remaining.length>1)return fail("target_mismatch","A test PCB document identity is ambiguous");
      if(remaining.length===1&&await api.dmt_Pcb.deletePcb(pcbId)!==true)
        return fail("cleanup_incomplete","EDA did not confirm deletion of an orphan test PCB",{orphan_pcb_uuid:pcbId});
      pcbs=await api.dmt_Pcb.getAllPcbsInfo();
      if(!Array.isArray(pcbs))return fail("unsupported","PCB document inventory is invalid during cleanup");
    }
  if(schematics.some(item=>item.parentProjectUuid===project.uuid&&testSchematicIds.includes(item.uuid)))
    for(const schematicId of testSchematicIds){
      const remaining=schematics.filter(item=>item.parentProjectUuid===project.uuid&&item.uuid===schematicId);
      if(remaining.length>1)return fail("target_mismatch","A test schematic document identity is ambiguous");
      if(remaining.length===1&&await api.dmt_Schematic.deleteSchematic(schematicId)!==true)
        return fail("cleanup_incomplete","EDA did not confirm deletion of an orphan test schematic",{orphan_schematic_uuid:schematicId});
      schematics=await api.dmt_Schematic.getAllSchematicsInfo();
      if(!Array.isArray(schematics))return fail("unsupported","Schematic document inventory is invalid during cleanup");
    }
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)return fail("unavailable","Project tree did not settle after document deletion");
  const finalBoards=await api.dmt_Board.getAllBoardsInfo();
  pcbs=await api.dmt_Pcb.getAllPcbsInfo();
  schematics=await api.dmt_Schematic.getAllSchematicsInfo();
  const sourcePcbPresent=pcbs.filter(item=>item.parentProjectUuid===project.uuid&&item.uuid===a.source_pcb_uuid).length===1;
  const sourceSchematicPresent=schematics.filter(item=>item.parentProjectUuid===project.uuid&&item.uuid===a.source_schematic_uuid).length===1;
  const copyPcbPresent=pcbs.some(item=>item.parentProjectUuid===project.uuid&&testPcbIds.includes(item.uuid));
  const copySchematicPresent=schematics.some(item=>item.parentProjectUuid===project.uuid&&testSchematicIds.includes(item.uuid));
  if(!sourcePcbPresent||!sourceSchematicPresent||!Array.isArray(finalBoards)||!Array.isArray(pcbs)||!Array.isArray(schematics))
    return fail("target_mismatch","Original or test document inventories could not be verified after cleanup");
  if(copyPcbPresent||copySchematicPresent)return {ok:false,status:"cleanup_incomplete",project_uuid:project.uuid,
    board_clone_removed:true,copy_pcb_document_present:copyPcbPresent,copy_schematic_document_present:copySchematicPresent,
    cleanup_verified:false,limitation:"One or more exact copied PCB/schematic documents remain after the supported deletion calls."};
  const sourceBoardPresent=finalBoards.filter(board=>board.parentProjectUuid===project.uuid&&
    board.pcb?.uuid===a.source_pcb_uuid&&board.schematic?.uuid===a.source_schematic_uuid).length===1;
  if(!sourceBoardPresent)return fail("target_mismatch","The original source Board relationship changed during cleanup");
  return {ok:true,status:"observed",project_uuid:project.uuid,deleted_copy_board_name:a.copy_board_name,
    deleted_copy_pcb_uuid:a.copy_pcb_uuid,deleted_copy_schematic_uuid:a.copy_schematic_uuid,
    deleted_additional_test_documents:additional.map(item=>({board_name:item.board_name,pcb_uuid:item.pcb_uuid,schematic_uuid:item.schematic_uuid})),
    source_pcb_still_present:true,source_schematic_still_present:true,copy_pcb_document_present:false,
    copy_schematic_document_present:false,cleanup_verified:true};
}catch(e){return {ok:false,status:"rejected",reason:String(e.message)};}
