// Search exact Device names in explicit libraries and compare exact UUID associations.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,read_only:true,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["lib_Device","search"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!isUuid(a.expected_project_uuid)||!isUuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||
   !isUuid(a.pcb_uuid)||!(a.library_uuid==="project"||isUuid(a.library_uuid))||!Array.isArray(a.queries)||a.queries.length<1||a.queries.length>24)
  return fail("rejected","Exact project, PCB, library and 1..24 Device identity queries are required");
for(const query of a.queries)
  if(!query||Object.keys(query).some(key=>!['device_uuid','device_name','symbol_uuid','footprint_uuids','search_properties'].includes(key))||
     !isUuid(query.device_uuid)||!isUuid(query.symbol_uuid)||typeof query.device_name!=="string"||
     !query.device_name||query.device_name.length>256||!Array.isArray(query.footprint_uuids)||
     query.footprint_uuids.length<1||query.footprint_uuids.length>16||query.footprint_uuids.some(value=>!isUuid(value))||
     (query.search_properties!==undefined&&(!Array.isArray(query.search_properties)||query.search_properties.length<1||
       query.search_properties.length>5||query.search_properties.some(property=>!property||Object.keys(property).some(key=>!['key','value'].includes(key))||
         !['supplierId','partCode','partNumber','value','name','symbolName','footprintName'].includes(property.key)||
         typeof property.value!=='string'||!property.value||property.value.length>256))))
    return fail("rejected","Every Device query must have exact source Device, Symbol, and Footprint identities");
if(a.queries.some(query=>query.search_properties?.length)&&!has("lib_Device","searchByProperties"))
  return fail("unsupported","lib_Device.searchByProperties is absent for the exact source-property queries");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.pcb_uuid||
   focused?.parentProjectUuid!==project.uuid||focused?.documentType!==3)
  return fail("target_mismatch","The exact registered project PCB must be focused for library search");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||
   boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The PCB is not uniquely associated with a Board in this project");
const results=[];
for(const query of a.queries){
  const hits=await api.lib_Device.search(query.device_name,a.library_uuid,undefined,undefined,100,1);
  if(!Array.isArray(hits)||hits.length>100)
    return fail("unsupported","Device search returned an invalid or oversized page",{device_uuid:query.device_uuid});
  const exactName=hits.filter(item=>item?.name===query.device_name);
  const propertySearchResults=[];
  for(const property of query.search_properties||[]){
    const propertyHits=await api.lib_Device.searchByProperties({[property.key]:property.value},
      a.library_uuid,undefined,undefined,100,1);
    if(!Array.isArray(propertyHits)||propertyHits.length>100)
      return fail("unsupported","Exact-property Device search returned an invalid or oversized page",
        {device_uuid:query.device_uuid,property_key:property.key});
    propertySearchResults.push({key:property.key,value:property.value,result_count:propertyHits.length,
      results:propertyHits.map(item=>({uuid:item.uuid,library_uuid:item.libraryUuid,name:item.name,
        supplier_id:item.supplierId??null,part_code:item.partCode??null,part_number:item.partNumber??null,
        value:item.value??item.otherProperty?.value??null,
        symbol_uuid:item.symbol?.uuid??item.symbolUuid??null,symbol_library_uuid:item.symbol?.libraryUuid??null,
        footprint_uuid:item.footprint?.uuid??item.footprintUuid??null,
        footprint_library_uuid:item.footprint?.libraryUuid??null}))});
  }
  results.push({source_device_uuid:query.device_uuid,source_device_name:query.device_name,
    source_symbol_uuid:query.symbol_uuid,source_footprint_uuids:query.footprint_uuids,
    exact_name_match_count:exactName.length,
    property_search_results:propertySearchResults,
    exact_name_matches:exactName.map(item=>({uuid:item.uuid,library_uuid:item.libraryUuid,name:item.name,
      symbol_uuid:item.symbol?.uuid??item.symbolUuid??null,symbol_library_uuid:item.symbol?.libraryUuid??null,
      footprint_uuid:item.footprint?.uuid??item.footprintUuid??null,
      footprint_library_uuid:item.footprint?.libraryUuid??null,
      other_property:item.otherProperty??null}))});
}
const finalProject=await api.dmt_Project.getCurrentProjectInfo();
const finalFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(finalProject?.uuid!==project.uuid||finalFocus?.uuid!==a.pcb_uuid||
   finalFocus?.parentProjectUuid!==project.uuid||finalFocus?.documentType!==3)
  return fail("target_mismatch","Project or PCB focus changed during Device search");
return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  library_uuid:a.library_uuid,query_count:results.length,results,
  limitation:"Search is fuzzy by API. Results are filtered to exact returned Device names and compared against exact source UUID associations; no library object is created or modified."};
