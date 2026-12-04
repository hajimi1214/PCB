// Export exact native Device library files for an explicit schematic/PCB comparison.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["lib_Device","get"],["lib_LibrariesList","getProjectLibraryUuid"],
  ["lib_LibrariesList","getSystemLibraryUuid"],["sys_FileManager","getDeviceFileByDeviceUuid"],
  ["sys_FileSystem","saveFileToFileSystem"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!isUuid(a.expected_project_uuid)||!isUuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||
    !isUuid(a.pcb_uuid)||typeof a.artifact_directory!=="string"||!a.artifact_directory||a.artifact_directory.length>512||
    !Array.isArray(a.device_uuids)||a.device_uuids.length<1||a.device_uuids.length>8||a.device_uuids.some(id=>!isUuid(id)))
  return fail("rejected","Exact project/PCB UUIDs, one managed artifact directory, and 1..8 Device UUIDs are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focus?.uuid!==a.pcb_uuid||focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
  return fail("target_mismatch","Exact project and PCB focus are required before Device-library export");
const boards=await api.dmt_Board.getAllBoardsInfo();
const associated=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid):[];
if(associated.length!==1||!associated[0].schematic?.uuid)
  return fail("target_mismatch","Target PCB does not have one exact Board-linked schematic");
const projectLibrary=await api.lib_LibrariesList.getProjectLibraryUuid();
const systemLibrary=await api.lib_LibrariesList.getSystemLibraryUuid();
const result=[];
for(const deviceUuid of [...new Set(a.device_uuids)]){
  let device=null;
  try{device=await api.lib_Device.get(deviceUuid);}catch(_){}
  if(!device&&projectLibrary)try{device=await api.lib_Device.get(deviceUuid,projectLibrary);}catch(_){}
  if(!device&&systemLibrary)try{device=await api.lib_Device.get(deviceUuid,systemLibrary);}catch(_){}
  const deviceLibraryUuid=device?.libraryUuid??null;
  if(!device||device.uuid!==deviceUuid||(deviceLibraryUuid!==null&&!isUuid(deviceLibraryUuid)))
    return fail("unavailable","Exact Device library item could not be resolved for package export",{device_uuid:deviceUuid});
  let file;
  try{file=await api.sys_FileManager.getDeviceFileByDeviceUuid(deviceUuid,deviceLibraryUuid??undefined,"elibz2");}
  catch(error){return fail("unavailable","EDA did not permit reading the exact native Device library package",
    {device_uuid:deviceUuid,device_library_uuid:deviceLibraryUuid,error_name:error?.name??null,error_message:String(error?.message??error).slice(0,200)});}
  if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>3*1024*1024)
    return fail("unsupported","Native Device library file is absent or exceeds the 3 MiB MCP transfer limit",{device_uuid:deviceUuid});
  const bytes=await file.arrayBuffer();
  if(!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)
    return fail("unsupported","Native Device library file size differs from its byte buffer",{device_uuid:deviceUuid});
  const hash=await globalThis.crypto.subtle.digest("SHA-256",bytes);
  const sha256=Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,"0")).join("");
  const artifactPath=`${a.artifact_directory.replace(/[\\/]+$/g,"")}/${deviceUuid}.elibz2`;
  let saved=false;
  try{saved=await api.sys_FileSystem.saveFileToFileSystem(artifactPath,file)===true;}catch(_){}
  if(typeof globalThis.btoa!=="function")return fail("unsupported","Bounded native Device transfer encoding is unavailable",{device_uuid:deviceUuid});
  let binary="";const view=new Uint8Array(bytes);const chunkSize=0x8000;
  for(let offset=0;offset<view.length;offset+=chunkSize)
    binary+=String.fromCharCode(...view.subarray(offset,Math.min(offset+chunkSize,view.length)));
  result.push({library_type:"DEVICE",device_uuid:deviceUuid,device_library_uuid:deviceLibraryUuid,device_name:device.name??null,
    file_type:"elibz2",local_path:artifactPath,bytes:file.size,sha256,
    file_save_confirmed:saved,bytes_base64:globalThis.btoa(binary)});
}
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||focusAfter?.parentProjectUuid!==project.uuid)
  return fail("target_mismatch","Project or PCB focus changed during Device-library export");
return {ok:true,status:"observed",read_only_design:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  schematic_uuid:associated[0].schematic.uuid,editor_version:has("sys_Environment","getEditorCurrentVersion")?
    api.sys_Environment.getEditorCurrentVersion():null,artifacts:result,
  limitation:"Device library bytes are transferred as bounded MCP data and can be persisted by the caller under its ignored local artifact directory. The action does not modify library or design objects."};
