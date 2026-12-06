// Resolve exact schematic Device/Footprint pairs and their native association.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["lib_Device","get"],["lib_Footprint","get"],
  ["lib_LibrariesList","getProjectLibraryUuid"],["lib_LibrariesList","getSystemLibraryUuid"],
  ["lib_LibrariesList","getPersonalLibraryUuid"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const isUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const isLibraryKey=value=>value==="project"||isUuid(value);
if(!isUuid(a.expected_project_uuid)||!isUuid(a.expected_document_uuid)||!isUuid(a.pcb_uuid)||
    a.expected_document_uuid!==a.pcb_uuid||!Array.isArray(a.pairs)||a.pairs.length<1||a.pairs.length>128)
  return fail("rejected","Exact project, focused PCB, and 1..128 Device/Footprint UUID pairs are required");
for(const pair of a.pairs)
  if(!pair||!isUuid(pair.device_uuid)||!isUuid(pair.footprint_uuid)||
     (pair.symbol_uuid!==undefined&&!isUuid(pair.symbol_uuid))||
     (pair.device_library_uuid!==undefined&&!isLibraryKey(pair.device_library_uuid))||
     (pair.symbol_library_uuid!==undefined&&!isLibraryKey(pair.symbol_library_uuid))||
     (pair.footprint_library_uuid!==undefined&&!isLibraryKey(pair.footprint_library_uuid)))
    return fail("rejected","A Device/Footprint pair contains an invalid UUID");
if(a.pairs.some(pair=>pair.symbol_uuid!==undefined)&&!has("lib_Symbol","get"))
  return fail("unsupported","lib_Symbol.get is absent for the requested exact Symbol UUIDs");
const project=await api.dmt_Project.getCurrentProjectInfo();
const current=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||current?.uuid!==a.expected_document_uuid||
    current?.parentProjectUuid!==project.uuid||current?.documentType!==3)
  return fail("target_mismatch","The exact project and focused PCB are required");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||
    boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The target PCB is not uniquely associated with a Board in this project");
const projectLibraryUuid=await api.lib_LibrariesList.getProjectLibraryUuid();
const systemLibraryUuid=await api.lib_LibrariesList.getSystemLibraryUuid();
const personalLibraryUuid=await api.lib_LibrariesList.getPersonalLibraryUuid();
// A project selector is a lookup entry point, not proof of an item's owner UUID.
// With no explicit owner, retain the existing exact-item-UUID contract.
const matchesItem=(item,uuid,owner)=>item?.uuid===uuid&&(!isUuid(owner)||item?.libraryUuid===owner);
const lookupAttempt=(item,uuid,owner,libraryUuid)=>({requested_library_uuid:libraryUuid??null,
  requested_owner_library_uuid:owner??null,found:matchesItem(item,uuid,owner),
  uuid_matches_requested:item?.uuid===uuid,
  owner_matches_requested:isUuid(owner)?item?.libraryUuid===owner:null,
  returned_uuid:item?.uuid??null,returned_library_uuid:item?.libraryUuid??null});
const records=[];
for(const pair of a.pairs){
  let device,footprint,symbol;
  const deviceErrors=[],footprintErrors=[],symbolErrors=[],deviceLookupAttempts=[],symbolLookupAttempts=[],footprintLookupAttempts=[];
  const deviceLibraries=[pair.device_library_uuid,undefined,projectLibraryUuid,personalLibraryUuid,systemLibraryUuid]
    .filter((value,index,values)=>(value===undefined||typeof value==="string"&&value)&&values.indexOf(value)===index);
  for(const libraryUuid of deviceLibraries){
    let item;
    try{item=libraryUuid===undefined?await api.lib_Device.get(pair.device_uuid):await api.lib_Device.get(pair.device_uuid,libraryUuid);}
    catch(error){deviceErrors.push({library_uuid:libraryUuid??null,name:error?.name??null,code:error?.code??null});}
    const attempt=lookupAttempt(item,pair.device_uuid,pair.device_library_uuid,libraryUuid);
    deviceLookupAttempts.push(attempt);
    if(attempt.found){device=item;break;}
  }
  const footprintLibraries=[pair.footprint_library_uuid,projectLibraryUuid,personalLibraryUuid,systemLibraryUuid,undefined]
    .filter((value,index,values)=>values.findIndex(item=>item===value)===index);
  for(const libraryUuid of footprintLibraries){
    try{footprint=await api.lib_Footprint.get(pair.footprint_uuid,libraryUuid);}
    catch(error){footprintErrors.push({library_uuid:libraryUuid??null,name:error?.name??null,code:error?.code??null});}
    const attempt=lookupAttempt(footprint,pair.footprint_uuid,pair.footprint_library_uuid,libraryUuid);
    footprintLookupAttempts.push(attempt);
    if(attempt.found)break;
    footprint=undefined;
  }
  if(pair.symbol_uuid){
    const symbolLibraries=[pair.symbol_library_uuid,projectLibraryUuid,personalLibraryUuid,systemLibraryUuid,undefined]
      .filter((value,index,values)=>values.findIndex(item=>item===value)===index);
    for(const libraryUuid of symbolLibraries){
      try{symbol=await api.lib_Symbol.get(pair.symbol_uuid,libraryUuid);}
      catch(error){symbolErrors.push({library_uuid:libraryUuid??null,name:error?.name??null,code:error?.code??null});}
      const attempt=lookupAttempt(symbol,pair.symbol_uuid,pair.symbol_library_uuid,libraryUuid);
      symbolLookupAttempts.push({...attempt,returned_type:symbol?.type??null});
      if(attempt.found)break;
      symbol=undefined;
    }
  }
  const association=device?.association??{};
  const devicePrimaryFootprintUuid=association.footprintUuid??association.footprint?.uuid??
    (Array.isArray(association.footprints)?association.footprints.find(item=>item?.isPrimary)?.uuid:null)??null;
  const associated=Array.isArray(association.footprints)?association.footprints.map(item=>({
    uuid:item?.uuid??null,libraryUuid:item?.libraryUuid??null,name:item?.name??null,isPrimary:item?.isPrimary??null
  })):[{uuid:association.footprintUuid??association.footprint?.uuid??null,
    libraryUuid:association.footprint?.libraryUuid??null,name:association.footprint?.name??null,isPrimary:true}];
  records.push({device_uuid:pair.device_uuid,footprint_uuid:pair.footprint_uuid,
    device_found:matchesItem(device,pair.device_uuid,pair.device_library_uuid),
    footprint_found:matchesItem(footprint,pair.footprint_uuid,pair.footprint_library_uuid),
    requested_device_library_uuid:pair.device_library_uuid??null,
    requested_footprint_library_uuid:pair.footprint_library_uuid??null,
    device_library_uuid:device?.libraryUuid??null,footprint_library_uuid:footprint?.libraryUuid??null,
    device_name:device?.name??null,footprint_name:footprint?.name??null,
    device_primary_footprint_uuid:devicePrimaryFootprintUuid,
    requested_footprint_is_device_bound:associated.some(item=>matchesItem(item,pair.footprint_uuid,pair.footprint_library_uuid)),
    ...(pair.symbol_uuid?{symbol_uuid:pair.symbol_uuid,symbol_found:matchesItem(symbol,pair.symbol_uuid,pair.symbol_library_uuid),
      requested_symbol_library_uuid:pair.symbol_library_uuid??null,
      symbol_library_uuid:symbol?.libraryUuid??null,symbol_name:symbol?.name??null,
      symbol_type:symbol?.type??null,
      symbol_lookup_errors:symbolErrors,symbol_lookup_attempts:symbolLookupAttempts}:{}),
    associated_footprints:associated,device_lookup_errors:deviceErrors,device_lookup_attempts:deviceLookupAttempts,
    footprint_lookup_errors:footprintErrors,
    footprint_lookup_attempts:footprintLookupAttempts});
}
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
if((await api.dmt_Project.getCurrentProjectInfo())?.uuid!==a.expected_project_uuid||focusAfter?.uuid!==a.expected_document_uuid)
  return fail("target_mismatch","Project or PCB focus changed during library resolution");
return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  project_library_uuid:projectLibraryUuid??null,personal_library_uuid:personalLibraryUuid??null,
  system_library_uuid:systemLibraryUuid??null,
  editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
  resolved_pairs:records,limitations:["Library resolution does not verify the native PCB component or its physical pad/net inventory."]};
