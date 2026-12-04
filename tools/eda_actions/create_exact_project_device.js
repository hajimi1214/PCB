// Create one explicitly journaled Device association in the exact isolated project library.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
let createApiInvoked=false;
const fail=(status,reason,extra={})=>({ok:false,status,read_only:false,create_api_invoked:createApiInvoked,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const safeErrorFields=error=>{
  if(!error||typeof error!=="object")return {};
  const fields={};
  for(const key of ["name","code","status","message","reason"]){
    let value;
    try{value=error[key];}catch(_){continue;}
    if(typeof value==="string"){
      value=value.replace(/\b(?:access[_-]?token|api[_-]?key|authorization)\s*[:=]\s*[^\s,;]+/gi,"[credential redacted]")
        .replace(/(?:[A-Za-z]:\\|\\\\)[^\s\"<>]+/g,"[path redacted]").slice(0,240);
      fields[key]=value;
    }else if(typeof value==="number"||typeof value==="boolean")fields[key]=value;
  }
  return fields;
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["dmt_Project","waitForReady"],
  ["lib_LibrariesList","getProjectLibraryUuid"],["lib_Device","search"],["lib_Device","create"],
  ["lib_Device","get"],["lib_Symbol","get"],["lib_Footprint","get"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!isUuid(a.expected_project_uuid)||!isUuid(a.pcb_uuid)||!isUuid(a.source_device_uuid)||
   !isUuid(a.symbol_uuid)||!(a.symbol_library_uuid==="project"||isUuid(a.symbol_library_uuid))||typeof a.symbol_type!=="number"||
   !(a.symbol_lookup_library_uuid==="project"||isUuid(a.symbol_lookup_library_uuid))||
   !Number.isFinite(a.symbol_type)||!Array.isArray(a.footprints)||a.footprints.length<1||a.footprints.length>16||
   typeof a.device_name!=="string"||a.device_name.length<8||a.device_name.length>160||
   !/^G1_SOURCE_[A-Z0-9_]+$/.test(a.device_name))
  return fail("rejected","Exact isolated-project, source Device/Symbol/Footprint identities and a reserved generated name are required");
if(a.footprints.some(row=>!row||Object.keys(row).some(key=>!['uuid','library_uuid','lookup_library_uuid','is_primary'].includes(key))||
   !isUuid(row.uuid)||!isUuid(row.library_uuid)||!(row.lookup_library_uuid==="project"||isUuid(row.lookup_library_uuid))||
   typeof row.is_primary!=="boolean"))
  return fail("rejected","Each project Device association must use exact source Footprint identities");
if(a.footprints.filter(row=>row.is_primary).length!==1||
   new Set(a.footprints.map(row=>`${row.library_uuid}:${row.uuid}`)).size!==a.footprints.length)
  return fail("rejected","Exactly one primary unique source Footprint association is required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.pcb_uuid||focused?.parentProjectUuid!==project.uuid||focused?.documentType!==3)
  return fail("target_mismatch","The exact registered project PCB must be focused for this project-library probe");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The target PCB is not uniquely associated with a Board in this project");
const projectLibraryUuid=await api.lib_LibrariesList.getProjectLibraryUuid();
if(typeof projectLibraryUuid!=="string"||!projectLibraryUuid)
  return fail("unavailable","The exact project library UUID is unavailable");
let symbol,symbolLookupLibraryUuid;
for(const libraryUuid of [...new Set([a.symbol_lookup_library_uuid,projectLibraryUuid,a.symbol_library_uuid,undefined])]){
  try{symbol=await api.lib_Symbol.get(a.symbol_uuid,libraryUuid);}catch(_){}
  if(symbol?.uuid===a.symbol_uuid&&symbol?.type===a.symbol_type&&symbol?.libraryUuid===a.symbol_library_uuid){
    symbolLookupLibraryUuid=libraryUuid;break;
  }
  symbol=undefined;
}
if(symbol?.uuid!==a.symbol_uuid||symbol?.type!==a.symbol_type||symbol?.libraryUuid!==a.symbol_library_uuid)
  return fail("target_mismatch","The exact source Symbol UUID, type, or returned owner library UUID did not resolve",
    {symbol_lookup_library_uuid:symbolLookupLibraryUuid??null,symbol_owner_library_uuid:symbol?.libraryUuid??null,
      expected_symbol_owner_library_uuid:a.symbol_library_uuid,symbol_type:symbol?.type??null,
      expected_symbol_type:a.symbol_type});
const resolvedFootprints=[];
for(const footprint of a.footprints){
  let item,lookupLibraryUuid;
  for(const libraryUuid of [...new Set([footprint.lookup_library_uuid,projectLibraryUuid,footprint.library_uuid,undefined])]){
    try{item=await api.lib_Footprint.get(footprint.uuid,libraryUuid);}catch(_){}
    if(item?.uuid===footprint.uuid&&item?.libraryUuid===footprint.library_uuid){lookupLibraryUuid=libraryUuid;break;}
    item=undefined;
  }
  if(item?.uuid!==footprint.uuid||item?.libraryUuid!==footprint.library_uuid)
    return fail("target_mismatch","The exact source Footprint UUID or returned owner library UUID did not resolve",
      {footprint_uuid:footprint.uuid,footprint_lookup_library_uuid:lookupLibraryUuid??null,
       footprint_owner_library_uuid:item?.libraryUuid??null,expected_footprint_owner_library_uuid:footprint.library_uuid});
  resolvedFootprints.push({uuid:item.uuid,libraryUuid:item.libraryUuid,name:item.name??null,
    lookup_library_uuid:lookupLibraryUuid??null});
}
const existing=await api.lib_Device.search(a.device_name,projectLibraryUuid,undefined,undefined,100,1);
if(!Array.isArray(existing)||existing.length>100)
  return fail("unsupported","Project-library Device-name collision check returned an invalid page");
if(existing.some(item=>item?.name===a.device_name))
  return fail("target_mismatch","The generated Device name already exists in the project library; do not create a duplicate");
const sourceBefore=await api.dmt_Project.getCurrentProjectInfo();
if(sourceBefore?.uuid!==project.uuid)return fail("target_mismatch","Project changed before the native Device creation");
const expectedFootprints=resolvedFootprints.map((row,index)=>({uuid:row.uuid,libraryUuid:row.libraryUuid,
  isPrimary:a.footprints[index].is_primary}));
let createdUuid;
try{
  createApiInvoked=true;
  createdUuid=await api.lib_Device.create(projectLibraryUuid,a.device_name,[],{
    symbol:{uuid:a.symbol_uuid,libraryUuid:symbol.libraryUuid},
    footprints:expectedFootprints
  },"G1 isolated source-device association test",{designator:"U",addIntoBom:true,addIntoPcb:true});
}catch(error){
  return fail("create_failed","The official Pro Device creation call raised an error; preserve this single attempt",
    {error_name:error?.name??null,
      error_message:typeof error?.message==="string"?safeErrorFields(error).message:"[unstructured native error object]",
      error_fields:safeErrorFields(error),
      source_device_uuid:a.source_device_uuid,project_library_uuid:projectLibraryUuid,device_name:a.device_name});
}
if(!isUuid(createdUuid))
  return fail("create_failed","EDA did not return one exact created Device UUID; treat this as the only attempt",
    {source_device_uuid:a.source_device_uuid,project_library_uuid:projectLibraryUuid,device_name:a.device_name});
const stable=await api.dmt_Project.waitForReady(project.uuid,30000);
const device=await api.lib_Device.get(createdUuid,projectLibraryUuid);
const association=device?.association??{};
const actualSymbols=Array.isArray(association.symbols)?association.symbols:
  (association.symbol?.uuid?[association.symbol]:[]);
const actualSymbol=actualSymbols[0]??{};
const actualFootprints=Array.isArray(association.footprints)?association.footprints:
  (association.footprint?.uuid||association.footprintUuid?[{uuid:association.footprint?.uuid??association.footprintUuid,
    libraryUuid:association.footprint?.libraryUuid??null,isPrimary:true}]:[]);
const normalizedActual=actualFootprints.map(row=>({uuid:row?.uuid??null,libraryUuid:row?.libraryUuid??null,
  isPrimary:row?.isPrimary??null})).sort((left,right)=>String(left.uuid).localeCompare(String(right.uuid)));
const normalizedExpected=expectedFootprints.map(row=>({uuid:row.uuid,libraryUuid:row.libraryUuid,
  isPrimary:row.isPrimary})).sort((left,right)=>String(left.uuid).localeCompare(String(right.uuid)));
const matches=device?.uuid===createdUuid&&device?.name===a.device_name&&actualSymbols.length===1&&
  actualSymbol.uuid===a.symbol_uuid&&actualSymbol.libraryUuid===symbol.libraryUuid&&
  (actualSymbol.type===undefined||actualSymbol.type===a.symbol_type)&&
  JSON.stringify(normalizedActual)===JSON.stringify(normalizedExpected);
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||focusAfter?.parentProjectUuid!==project.uuid||focusAfter?.documentType!==3)
  return fail("created_target_drift","Device was created, but project/PCB focus changed before verification",
    {created_device_uuid:createdUuid,project_library_uuid:projectLibraryUuid});
return {ok:matches&&stable===true,status:matches&&stable===true?"created_and_verified":"created_unverified",
  read_only:false,create_api_invoked:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,project_library_uuid:projectLibraryUuid,
  source_device_uuid:a.source_device_uuid,created_device_uuid:createdUuid,device_name:a.device_name,
  source_symbol:{uuid:a.symbol_uuid,library_uuid:a.symbol_library_uuid,type:a.symbol_type},
  source_symbol_lookup_library_uuid:symbolLookupLibraryUuid??null,
  created_device_library_uuid:device?.libraryUuid??null,
  created_device_symbol:{uuid:actualSymbol.uuid??actualSymbol.symbolUuid??null,
    library_uuid:actualSymbol.libraryUuid??null,type:actualSymbol.type??association.symbolType??null},
  expected_footprints:normalizedExpected,actual_footprints:normalizedActual,
  project_tree_ready:stable===true,
  limitation:"This is one isolated project-library Device association test. It does not assert pin-to-pad mapping, and it is not a production rule or a placement/DRC pass."};
