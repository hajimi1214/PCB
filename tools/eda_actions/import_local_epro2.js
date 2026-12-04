// Import one isolated EPRO2 archive into a new local EPRJ3 project while EDA is offline.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isSha256=value=>typeof value==="string"&&/^[0-9a-f]{64}$/.test(value);
const normalize=value=>String(value||"").replace(/\\/g,"/").replace(/\/+$/g,"");
for(const [group,method] of [
  ["sys_Environment","isClient"],["sys_Environment","isJLCEDAProEdition"],
  ["sys_Environment","isOnlineMode"],["sys_Environment","isHalfOfflineMode"],["sys_Environment","isOfflineMode"],
  ["sys_Environment","getEditorCurrentVersion"],["dmt_Project","getCurrentProjectInfo"],
  ["dmt_Project","openProject"],["dmt_Project","waitForReady"],["dmt_Board","getAllBoardsInfo"],
  ["sys_FileSystem","readFileFromFileSystem"],["sys_FileManager","importProjectByProjectFile"]
]) if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(api.sys_Environment.isClient()!==true||api.sys_Environment.isJLCEDAProEdition()!==true)
  return fail("unsupported","Local EPRO2 conversion requires the JLCEDA Pro desktop client");
const online=api.sys_Environment.isOnlineMode();
const halfOffline=api.sys_Environment.isHalfOfflineMode();
const offline=api.sys_Environment.isOfflineMode();
if(online===true||!(halfOffline===true||offline===true))
  return fail("unsupported","Local EPRJ3 import requires JLCEDA half-offline or offline mode; online mode can ignore the local destination");
const project=await api.dmt_Project.getCurrentProjectInfo();
if(project?.uuid)return fail("target_mismatch","Local archive conversion requires a blank EDA session");
const sourcePath=normalize(a.source_path),targetDirectory=normalize(a.project_directory);
const g0Scope=sourcePath.endsWith("/local/g0/source-project.epro2")&&
  targetDirectory.endsWith("/local/g0/native-project");
const publicSource=/\/local\/board-challenges\/sources\/[a-z0-9-]+\/[0-9a-f]{40}\/[^/]+\.epro2$/i.test(sourcePath);
const publicTarget=/\/local\/drawing\/public-projects\/([0-9a-f]{64})$/.exec(targetDirectory);
const publicScope=publicSource&&publicTarget&&publicTarget[1]===a.expected_source_sha256;
if(sourcePath.includes("/../")||targetDirectory.includes("/../")||
    !(g0Scope||publicScope)||!isSha256(a.expected_source_sha256))
  return fail("rejected","Only the hash-pinned G0 archive path or a registered public-source path with its hash-named ignored EPRJ3 destination is accepted");
let file;
try{file=await api.sys_FileSystem.readFileFromFileSystem(sourcePath);}
catch(error){return fail("unavailable","EDA could not read the local isolated EPRO2 archive",{error_name:error?.name??null});}
if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>100*1024*1024)
  return fail("unsupported","Isolated EPRO2 archive is absent or exceeds the 100 MiB limit");
const bytes=await file.arrayBuffer();
if(!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)
  return fail("unsupported","EDA archive byte count is inconsistent");
const digest=await globalThis.crypto.subtle.digest("SHA-256",bytes);
const sourceSha256=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
if(sourceSha256!==a.expected_source_sha256)
  return fail("target_mismatch","Isolated EPRO2 archive SHA-256 differs from the recorded source");
let imported;
try{
  imported=await api.sys_FileManager.importProjectByProjectFile(file,"JLCEDA Pro",
    {associateFootprint:true,associate3DModel:false},
    {operation:"Offline Client Local Path",folderPath:targetDirectory,fileFormat:"eprj3"});
}catch(error){return fail("failed","JLCEDA Pro rejected the local EPRO2-to-EPRJ3 import",
  {source_sha256:sourceSha256,error_name:error?.name??null,error_message:String(error?.message??error).slice(0,240)});}
if(!imported||typeof imported.uuid!=="string"||!imported.uuid)
  return fail("partial","EDA import returned no exact local project identity",
    {source_sha256:sourceSha256,project_created:false});
let opened=false,ready=false,observedProject=null,boards=null;
try{
  opened=await api.dmt_Project.openProject(imported.uuid)===true;
  if(opened)ready=await api.dmt_Project.waitForReady(imported.uuid,60000)===true;
  if(ready){
    observedProject=await api.dmt_Project.getCurrentProjectInfo();
    boards=await api.dmt_Board.getAllBoardsInfo();
  }
}catch(error){return fail("partial","Local EPRJ3 was imported but its native project tree could not be verified",
  {source_sha256:sourceSha256,project_uuid:imported.uuid,project_directory:targetDirectory,
   project_created:true,opened,ready,error_name:error?.name??null});}
if(!opened||!ready||observedProject?.uuid!==imported.uuid||!Array.isArray(boards)||boards.length===0||boards.length>64||
   boards.some(board=>board?.parentProjectUuid!==imported.uuid||!board?.pcb?.uuid||!board?.schematic?.uuid))
  return fail("partial","Local EPRJ3 import did not produce a ready project with complete Board associations",
    {source_sha256:sourceSha256,project_uuid:imported.uuid,project_directory:targetDirectory,
     project_created:true,opened,ready,observed_project_uuid:observedProject?.uuid??null,
     board_count:Array.isArray(boards)?boards.length:null});
if(await api.sys_Environment.isOnlineMode()===true)
  return fail("target_mismatch","EDA mode changed during local import; verify the exact local project before any further action",
    {source_sha256:sourceSha256,project_uuid:imported.uuid,project_directory:targetDirectory,project_created:true});
return {ok:true,status:"local_project_imported",local_only:true,cloud_upload:false,
  editor_version:api.sys_Environment.getEditorCurrentVersion(),project_uuid:imported.uuid,
  project_directory:targetDirectory,source_sha256:sourceSha256,
  boards:boards.map(board=>({board_name:board.name,pcb_uuid:board.pcb.uuid,
    schematic_uuid:board.schematic.uuid,schematic_page_count:Array.isArray(board.schematic.page)?board.schematic.page.length:null})),
  limitation:"Project import and Board associations are verified. Schematic-derived PCB import, physical Pin/Pad/Net comparison, native save persistence and independent reopen still require separate checks."};
