// Probe one exact JLCEDA Device package getter without changing design or library objects.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,read_only_design:true,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const isLibraryId=value=>value==="project"||isUuid(value);
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["lib_LibrariesList","getProjectLibraryUuid"],
  ["lib_LibrariesList","getPersonalLibraryUuid"],["lib_LibrariesList","getSystemLibraryUuid"],
  ["sys_FileManager","getDeviceFileByDeviceUuid"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!isUuid(a.expected_project_uuid)||!isUuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||
   !isUuid(a.pcb_uuid)||!isUuid(a.device_uuid))
  return fail("rejected","One exact project, focused PCB and Device UUID are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.pcb_uuid||
   focused?.parentProjectUuid!==project.uuid||focused?.documentType!==3)
  return fail("target_mismatch","The exact project PCB must be focused before the read-only Device package probe");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||
   boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid&&board?.schematic?.uuid).length!==1)
  return fail("target_mismatch","Target PCB is not uniquely associated with a Board-linked schematic");
const libraryIds=[
  await api.lib_LibrariesList.getProjectLibraryUuid(),
  await api.lib_LibrariesList.getPersonalLibraryUuid(),
  await api.lib_LibrariesList.getSystemLibraryUuid(),
];
const candidates=[...new Set([...libraryIds.filter(isLibraryId),null])];
const lookups=[];let captured=null;
for(const libraryUuid of candidates){
  try{
    const file=await api.sys_FileManager.getDeviceFileByDeviceUuid(a.device_uuid,libraryUuid??undefined,"elibz2");
    if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>3*1024*1024){
      lookups.push({library_uuid:libraryUuid,status:"unavailable",bytes:Number.isFinite(file?.size)?file.size:null});
      continue;
    }
    const buffer=await file.arrayBuffer();
    if(!(buffer instanceof ArrayBuffer)||buffer.byteLength!==file.size){
      lookups.push({library_uuid:libraryUuid,status:"invalid_size"});
      continue;
    }
    const digest=await globalThis.crypto.subtle.digest("SHA-256",buffer);
    const sha256=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
    const bytes=new Uint8Array(buffer);let binary="";
    for(let offset=0;offset<bytes.length;offset+=0x8000)
      binary+=String.fromCharCode(...bytes.subarray(offset,Math.min(offset+0x8000,bytes.length)));
    captured={device_uuid:a.device_uuid,library_uuid:libraryUuid,file_name:typeof file.name==="string"?file.name:null,
      file_type:"elibz2",bytes:file.size,sha256,bytes_base64:globalThis.btoa(binary)};
    lookups.push({library_uuid:libraryUuid,status:"observed",bytes:file.size,sha256});
    break;
  }catch(error){
    lookups.push({library_uuid:libraryUuid,status:"rejected",error_name:error?.name??null,
      error_message:String(error?.message??error).slice(0,160)});
  }
}
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||
   focusAfter?.parentProjectUuid!==project.uuid||focusAfter?.documentType!==3)
  return fail("target_mismatch","Project or PCB focus changed during the Device package probe");
return {ok:true,status:captured?"observed":"unavailable",read_only_design:true,
  project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,device_uuid:a.device_uuid,
  editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
  library_uuid_candidates:candidates,lookups,artifact:captured,
  limitation:"This exact-UUID package probe reads a bounded native Device file only. It does not create or modify library/design objects and does not itself decode or validate Pin-to-Pad mappings."};
