// Read bounded exact Symbol and Footprint library sources referenced by imported Device pairs.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["lib_Device","get"],["lib_Symbol","getDocumentSource"],
  ["lib_Footprint","getDocumentSource"],["lib_LibrariesList","getProjectLibraryUuid"],
  ["lib_LibrariesList","getSystemLibraryUuid"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const isLibraryKey=value=>value==="project"||uuid(value);
if(!uuid(a.expected_project_uuid)||!uuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||
   !uuid(a.pcb_uuid)||!Array.isArray(a.pairs)||a.pairs.length<1||a.pairs.length>16)
  return fail("rejected","Exact project/PCB and 1..16 Device/Footprint/optional Symbol UUID pairs are required");
for(const pair of a.pairs){
  if(!pair||!uuid(pair.device_uuid)||!uuid(pair.footprint_uuid)||
     (pair.symbol_uuid!==undefined&&!uuid(pair.symbol_uuid))||
     (pair.symbol_library_uuid!==undefined&&!isLibraryKey(pair.symbol_library_uuid))||
     (pair.footprint_library_uuid!==undefined&&!isLibraryKey(pair.footprint_library_uuid)))
    return fail("rejected","A library source pair contains an invalid exact UUID");
}
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.pcb_uuid||
   focused?.parentProjectUuid!==project.uuid||focused?.documentType!==3)
  return fail("target_mismatch","The exact project PCB must be focused before library source reads");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||
   boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The PCB is not uniquely associated with a Board");
const projectLibrary=await api.lib_LibrariesList.getProjectLibraryUuid();
const systemLibrary=await api.lib_LibrariesList.getSystemLibraryUuid();
const projectLibraryUuid=isLibraryKey(projectLibrary)?projectLibrary:undefined;
const systemLibraryUuid=isLibraryKey(systemLibrary)?systemLibrary:undefined;
const readLibrarySource=async(kind,objectUuid,libraryUuid)=>{
  const group=kind==="symbol"?api.lib_Symbol:api.lib_Footprint;
  const fileMethod=kind==="symbol"?"getSymbolFileBySymbolUuid":"getFootprintFileByFootprintUuid";
  const libraryCandidates=[libraryUuid,projectLibraryUuid,systemLibraryUuid,undefined]
    .filter(value=>value===undefined||isLibraryKey(value))
    .filter((value,index,values)=>index===values.findIndex(item=>item===value));
  const lookupAttempts=[];let source,matchedLibrary,parsedSource;
  for(const candidate of libraryCandidates){
    try{source=await group.getDocumentSource(objectUuid,candidate);}
    catch(error){lookupAttempts.push({library_uuid:candidate??null,status:"rejected",error_name:error?.name??null});continue;}
    lookupAttempts.push({library_uuid:candidate??null,status:typeof source==="string"&&source.length?"observed":"unavailable"});
    if(typeof source==="string"&&source.length){
      try{parsedSource=JSON.parse(source);matchedLibrary=candidate;break;}
      catch(_){
        lookupAttempts[lookupAttempts.length-1].status="unsupported_malformed_source";
        source=undefined;
      }
    }
  }
  if(!parsedSource){
    const geometryMethod="getGeometry";
    if(typeof group?.[geometryMethod]==="function"){
      for(const candidate of libraryCandidates.filter(isLibraryKey)){
        let geometry;
        try{
          geometry=await group[geometryMethod](objectUuid,candidate);
        }catch(error){
          lookupAttempts.push({library_uuid:candidate??null,source:"native_geometry",status:"rejected",
            error_name:error?.name??null,error_message:String(error?.message??error).slice(0,160)});
          continue;
        }
        const records=kind==="symbol"?geometry?.pins:geometry?.pads;
        if(Array.isArray(records)&&records.length<=5000){
          const normalized=kind==="symbol"?records.map(item=>({primitive_id:item?.pinId??null,
            pin_number:item?.pinNumber??null,pin_name:item?.pinName??null,direction:item?.direction??null})):
            records.map(item=>({primitive_id:item?.padId??null,pad_number:item?.padNumber??null,
              type:item?.type??null,shape:item?.shape??null,plated:item?.plated??null,
              hole_type:item?.holeType??null,hole_diameter:item?.holeDiameter??null}));
          lookupAttempts.push({library_uuid:candidate??null,source:"native_geometry",status:"observed"});
          return {status:"geometry_observed",library_uuid:candidate??null,geometry_count:records.length,
            geometry_records:normalized,lookup_attempts:lookupAttempts};
        }
        lookupAttempts.push({library_uuid:candidate??null,source:"native_geometry",
          status:geometry?"unsupported_shape":"unavailable"});
      }
    }
    if(typeof api?.sys_FileManager?.[fileMethod]!=="function")
      return {status:"unavailable",bytes:null,sha256:null,source:null,lookup_attempts:lookupAttempts,
        file_lookup_status:"getter_absent"};
    for(const candidate of libraryCandidates){
      let file;
      try{file=await api.sys_FileManager[fileMethod](objectUuid,candidate,"elibz2");}
      catch(error){
        lookupAttempts.push({library_uuid:candidate??null,source:"native_file",status:"rejected",
          error_name:error?.name??null,error_message:String(error?.message??error).slice(0,160)});
        continue;
      }
      if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>1536*1024){
        lookupAttempts.push({library_uuid:candidate??null,source:"native_file",status:"unavailable",
          byte_length:Number.isFinite(file?.size)?file.size:null});
        continue;
      }
      let buffer;
      try{buffer=await file.arrayBuffer();}
      catch(error){
        lookupAttempts.push({library_uuid:candidate??null,source:"native_file",status:"rejected",
          error_name:error?.name??null,error_message:String(error?.message??error).slice(0,160)});
        continue;
      }
      if(!(buffer instanceof ArrayBuffer)||buffer.byteLength!==file.size){
        lookupAttempts.push({library_uuid:candidate??null,source:"native_file",status:"invalid_bytes"});
        continue;
      }
      const digest=await globalThis.crypto.subtle.digest("SHA-256",buffer);
      const sha256=Array.from(new Uint8Array(digest),value=>value.toString(16).padStart(2,"0")).join("");
      const bytes=new Uint8Array(buffer);let binary="";const chunkSize=0x8000;
      for(let offset=0;offset<bytes.length;offset+=chunkSize)
        binary+=String.fromCharCode(...bytes.subarray(offset,Math.min(offset+chunkSize,bytes.length)));
      lookupAttempts.push({library_uuid:candidate??null,source:"native_file",status:"observed",file_name:
        typeof file.name==="string"?file.name:null});
      return {status:"native_file_captured",library_uuid:candidate??null,bytes:file.size,sha256,
        file_name:typeof file.name==="string"?file.name:null,file_type:"elibz2",bytes_base64:globalThis.btoa(binary),
        lookup_attempts:lookupAttempts};
    }
    return {status:"unavailable",bytes:null,sha256:null,source:null,lookup_attempts:lookupAttempts};
  }
  const bytes=new TextEncoder().encode(source);
  if(bytes.length>1024*1024)return {status:"rejected_oversize",bytes:bytes.length,sha256:null,source:null};
  const digest=await globalThis.crypto.subtle.digest("SHA-256",bytes);
  const sha256=Array.from(new Uint8Array(digest),value=>value.toString(16).padStart(2,"0")).join("");
  const parsed=parsedSource;
  const arrays=Object.entries(parsed).filter(([,value])=>Array.isArray(value));
  const records=[];
  for(const [collection,items] of arrays){
    if(items.length>2000)return {status:"rejected_item_limit",bytes:bytes.length,sha256,source:null};
    for(const item of items){
      if(!item||typeof item!=="object")continue;
      if(kind==="symbol"){
        const pinNumber=item.pinNumber??item.number??item.no??item.pin;
        if(pinNumber!==undefined)records.push({collection,primitive_id:item.primitiveId??item.primitive_id??item.id??null,
          pin_number:String(pinNumber),pin_name:item.pinName??item.name??null});
      }else if(item.padNumber!==undefined||item.number!==undefined||item.no!==undefined){
        const padNumber=item.padNumber??item.number??item.no;
        records.push({collection,primitive_id:item.primitiveId??item.primitive_id??item.id??item.padId??null,
          pad_number:String(padNumber),type:item.type??null,shape:item.shape??null,hole_type:item.holeType??null,
          plated:item.plated??null});
      }
    }
  }
  return {status:"observed",library_uuid:matchedLibrary??null,bytes:bytes.length,sha256,top_level_keys:Object.keys(parsed).slice(0,64),
    array_collections:arrays.map(([collection,items])=>({collection,count:items.length})),records,lookup_attempts:lookupAttempts,source};
};
const pairs=[];
for(const pair of a.pairs){
  let device;
  for(const library of [undefined,projectLibraryUuid,systemLibraryUuid].filter((value,index,values)=>index===values.indexOf(value))){
    try{device=await api.lib_Device.get(pair.device_uuid,library);}catch(_){}
    if(device?.uuid===pair.device_uuid)break;
    device=undefined;
  }
  if(!device)return fail("unavailable","Exact Device could not be resolved before reading its associations",{device_uuid:pair.device_uuid});
  const symbolUuid=pair.symbol_uuid??device.association?.symbolUuid??device.association?.symbol?.uuid??null;
  if(!uuid(symbolUuid))return fail("unsupported","Device package did not expose one exact Symbol UUID",{device_uuid:pair.device_uuid});
  const symbolLibrary=pair.symbol_library_uuid??device.association?.symbol?.libraryUuid??device.libraryUuid??undefined;
  const footprintLibrary=pair.footprint_library_uuid??device.association?.footprint?.libraryUuid??undefined;
  const symbol=await readLibrarySource("symbol",symbolUuid,symbolLibrary);
  const footprint=await readLibrarySource("footprint",pair.footprint_uuid,footprintLibrary);
  pairs.push({device_uuid:pair.device_uuid,symbol_uuid:symbolUuid,footprint_uuid:pair.footprint_uuid,
    symbol_library_uuid:symbolLibrary??null,footprint_library_uuid:footprintLibrary??null,symbol,footprint});
}
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
if((await api.dmt_Project.getCurrentProjectInfo())?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||
   focusAfter?.parentProjectUuid!==project.uuid||focusAfter?.documentType!==3)
  return fail("target_mismatch","Project or PCB focus changed during exact library source capture");
return {ok:true,status:"observed",read_only_design:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  project_library_uuid:projectLibraryUuid??null,system_library_uuid:systemLibraryUuid??null,pairs,
  limitation:"Exact symbol/footprint source records are returned for independent decoding. Similar names or matching pad numbers are not treated as a binding proof."};
