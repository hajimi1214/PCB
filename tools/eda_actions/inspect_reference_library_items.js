// Check whether exact schematic-imported device and footprint IDs resolve in the current EDA libraries.
const a=__CLI__.args||{};const api=typeof eda==="undefined"?null:eda;
if(!/^[0-9a-f]{8,64}$/i.test(a.device_uuid||"")||!/^[0-9a-f]{8,64}$/i.test(a.footprint_uuid||""))
  return {ok:false,status:"rejected",reason:"Exact device and footprint UUIDs are required"};
for(const [group,method] of [["lib_Device","get"],["lib_Footprint","get"],["lib_Footprint","getDocumentSource"],
  ["lib_LibrariesList","getSystemLibraryUuid"],["lib_LibrariesList","getProjectLibraryUuid"]])
  if(typeof api?.[group]?.[method]!=="function")return {ok:false,status:"unsupported",reason:`${group}.${method} is absent`};
try{
  const probe=async(stage,action)=>{try{return {value:await action()};}catch(error){return {error:{name:error?.name??null,message:error?.message??null,code:error?.code??null,text:String(error)}};}};
  const systemResult=await probe("system-library",()=>api.lib_LibrariesList.getSystemLibraryUuid());
  const systemLibraryUuid=systemResult.value;
  const projectResult=await probe("project-library",()=>api.lib_LibrariesList.getProjectLibraryUuid());
  const projectLibraryUuid=projectResult.value;
  const deviceDefault=await probe("device-default",()=>api.lib_Device.get(a.device_uuid));
  const footprintDefault=await probe("footprint-default",()=>api.lib_Footprint.get(a.footprint_uuid));
  const deviceProject=!deviceDefault.value&&projectLibraryUuid?await probe("device-project",()=>api.lib_Device.get(a.device_uuid,projectLibraryUuid)):{value:undefined};
  const footprintProject=!footprintDefault.value&&projectLibraryUuid?await probe("footprint-project",()=>api.lib_Footprint.get(a.footprint_uuid,projectLibraryUuid)):{value:undefined};
  const deviceSystem=!deviceDefault.value&&systemLibraryUuid?await probe("device-system",()=>api.lib_Device.get(a.device_uuid,systemLibraryUuid)):{value:undefined};
  const footprintSystem=!footprintDefault.value&&systemLibraryUuid?await probe("footprint-system",()=>api.lib_Footprint.get(a.footprint_uuid,systemLibraryUuid)):{value:undefined};
  const device=deviceDefault.value,footprint=footprintDefault.value;
  const fallbackDevice=deviceSystem.value,fallbackFootprint=footprintSystem.value;
  const resolvedDevice=device||deviceProject.value||fallbackDevice,resolvedFootprint=footprint||footprintProject.value||fallbackFootprint;
  const association=resolvedDevice?.association??{};
  const associatedFootprints=Array.isArray(association.footprints)?association.footprints.map(item=>({
    uuid:item?.uuid??null,libraryUuid:item?.libraryUuid??null,name:item?.name??null,isPrimary:item?.isPrimary??null
  })):[{uuid:association.footprintUuid??association.footprint?.uuid??null,
    libraryUuid:association.footprint?.libraryUuid??null,name:association.footprint?.name??null,isPrimary:true}];
  const requestedFootprintIsDeviceBound=associatedFootprints.some(item=>item.uuid===a.footprint_uuid);
  let footprintSource={status:"unavailable",lookup_mode:null,byte_length:null,top_level_keys:[],collections:[],pad_geometry:[]};
  if(resolvedFootprint){
    try{
      const candidates=[resolvedFootprint.libraryUuid,projectLibraryUuid,systemLibraryUuid,undefined]
        .filter((value,index,values)=>values.findIndex(candidate=>candidate===value)===index);
      let source,lookupMode=null;
      for(const candidate of candidates){
        try{source=await api.lib_Footprint.getDocumentSource(a.footprint_uuid,candidate);}catch(_){source=undefined;}
        if(typeof source==="string"&&source.length){
          lookupMode=candidate===resolvedFootprint.libraryUuid?"exact_library":
            candidate===projectLibraryUuid?"project_library":candidate===systemLibraryUuid?"system_library":"default_library";
          break;
        }
      }
      if(typeof source==="string"&&source.length){
        const byteLength=new TextEncoder().encode(source).length;
        if(byteLength>4*1024*1024)throw new Error("Exact footprint source exceeds the local 4 MiB read limit");
        let parsed;
        try{parsed=JSON.parse(source);}catch(_){parsed=null;}
        const padGeometry=[],counts=new Map();let documentUuid=null,documentType=null;
        if(parsed&&typeof parsed==="object"){
          const arrays=Object.entries(parsed).filter(([,value])=>Array.isArray(value));
          for(const [collection,items] of arrays){
            for(const item of items){
              if(!item||typeof item!=="object"||
                  !("padNumber" in item||"pad_number" in item||"padId" in item||"pad_id" in item))continue;
              padGeometry.push({collection,primitive_id:item.padId??item.pad_id??item.primitiveId??item.id??null,
                pad_number:item.padNumber??item.pad_number??item.number??item.no??null,
                type:item.type??item.padType??null,shape:item.shape??item.padShape??null,
                hole_type:item.holeType??item.hole_type??item.hole?.holeType??null,
                hole_width:item.holeDiameter??item.hole?.width??item.drill??null,
                hole_height:item.hole?.height??item.holeDiameter??item.drill??null});
              if(padGeometry.length>=1000)break;
            }
            if(padGeometry.length>=1000)break;
          }
          footprintSource={status:"observed",source_format:"json",lookup_mode:lookupMode,byte_length:byteLength,
            top_level_keys:Object.keys(parsed).slice(0,64),collections:arrays.map(([key,value])=>({
              key,count:value.length,first_record_keys:value.length&&value[0]&&typeof value[0]==="object"?Object.keys(value[0]).slice(0,48):[]})).slice(0,64),
            pad_geometry:padGeometry};
        }else{
          for(const line of source.split("\n")){
            const split=line.indexOf("||");if(split<0)continue;
            let shell,body;
            try{shell=JSON.parse(line.slice(0,split).replace(/\r$/,""));body=JSON.parse(line.slice(split+2).replace(/\|\r?$/,""));}
            catch(_){throw new Error("Exact footprint native source contains a malformed record");}
            counts.set(shell.type,(counts.get(shell.type)||0)+1);
            if(shell.type==="DOCHEAD"){
              documentUuid=body.uuid??null;documentType=body.docType??null;
            }
            if(shell.type==="PAD")padGeometry.push({primitive_id:shell.id??null,pad_number:body.num??null,
              type:body.padType??null,shape:body.defaultPad??null,hole_type:body.hole?.holeType??null,
              hole_width:body.hole?.width??null,hole_height:body.hole?.height??null,plated:body.plated??null});
            if(counts.size>64||padGeometry.length>1000)throw new Error("Exact footprint native source exceeds the record limit");
          }
          if(documentType!=="FOOTPRINT"||documentUuid!==a.footprint_uuid)
            throw new Error("Native footprint document source identity differs from the requested UUID");
          footprintSource={status:"observed",source_format:"jlceda_native_records",lookup_mode:lookupMode,
            byte_length:byteLength,document_uuid:documentUuid,document_type:documentType,
            record_counts:Object.fromEntries(counts),top_level_keys:[],collections:[],pad_geometry:padGeometry};
        }
      }else footprintSource={status:"unsupported",lookup_mode:lookupMode,byte_length:null,top_level_keys:[],collections:[],pad_geometry:[]};
    }catch(error){footprintSource={status:"error",byte_length:null,top_level_keys:[],collections:[],
      pad_geometry:[],error:{name:error?.name??null,message:error?.message??null,code:error?.code??null}};}
  }
  return {ok:true,status:"observed",device_found:!!resolvedDevice,footprint_found:!!resolvedFootprint,
    device_uuid:a.device_uuid,footprint_uuid:a.footprint_uuid,
    device_library_uuid:resolvedDevice?.libraryUuid??null,footprint_library_uuid:resolvedFootprint?.libraryUuid??null,
    device_name:resolvedDevice?.name??null,footprint_name:resolvedFootprint?.name??null,
    device_footprint_binding:{associated_footprints:associatedFootprints,requested_footprint_is_device_bound:requestedFootprintIsDeviceBound},
    footprint_source:footprintSource,
    lookup_errors:{system:systemResult.error??null,project:projectResult.error??null,device_default:deviceDefault.error??null,footprint_default:footprintDefault.error??null,
      device_project:deviceProject.error??null,footprint_project:footprintProject.error??null,
      device_system:deviceSystem.error??null,footprint_system:footprintSystem.error??null},
    limitation:"Library records and the exact footprint document source are inspected by UUID. This does not prove PCB pad/net import parity."};
}catch(error){
  let detail;
  try{detail={name:error?.name??null,message:error?.message??null,code:error?.code??null,text:String(error)};}catch(_){detail={text:"Unable to describe error"};}
  return {ok:false,status:"unavailable",detail};
}
