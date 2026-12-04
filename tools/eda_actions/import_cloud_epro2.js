// Upload one hash-pinned isolated Pro archive to a named new personal test project.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const isSha256=value=>typeof value==="string"&&/^[0-9a-f]{64}$/.test(value);
const normalize=value=>String(value||"").replace(/\\/g,"/").replace(/\/+$/g,"");
for(const [group,method] of [
  ["sys_Environment","isClient"],["sys_Environment","isJLCEDAProEdition"],["sys_Environment","isOnlineMode"],
  ["sys_Environment","getEditorCurrentVersion"],["sys_Environment","getUserInfo"],
  ["dmt_Project","getCurrentProjectInfo"],["dmt_Project","getAllProjectsUuid"],["dmt_Project","getProjectInfo"],
  ["dmt_Project","openProject"],["dmt_Project","waitForReady"],["dmt_Board","getAllBoardsInfo"],
  ["dmt_Team","getAllTeamsInfo"],["sys_FileSystem","readFileFromFileSystem"],
  ["sys_FileManager","importProjectByProjectFile"]
])if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(api.sys_Environment.isClient()!==true||api.sys_Environment.isJLCEDAProEdition()!==true||
   api.sys_Environment.isOnlineMode()!==true)
  return fail("unsupported","Account project import requires the online JLCEDA Pro desktop client");
const projectSlug=a.project_slug;
const friendlyName=a.project_friendly_name;
const sourcePath=normalize(a.source_path);
if(!/^[a-z0-9][a-z0-9-]{2,47}$/.test(projectSlug||"")||
   typeof friendlyName!=="string"||friendlyName.length<4||friendlyName.length>80||
   !sourcePath.endsWith("/local/g0/source-project.epro2")||sourcePath.includes("/../")||
   !isSha256(a.expected_source_sha256))
  return fail("rejected","Only the hash-pinned isolated G0 EPRO2 archive and a bounded exact project name are accepted");
const current=await api.dmt_Project.getCurrentProjectInfo();
if(current?.uuid)return fail("target_mismatch","Cloud archive import requires a blank EDA session");
const user=api.sys_Environment.getUserInfo();
if(typeof user?.uuid!=="string"||!user.uuid)
  return fail("unavailable","EDA does not report an authenticated user for the authorized account import");
const teams=await api.dmt_Team.getAllTeamsInfo();
if(!Array.isArray(teams)||teams.length>64)return fail("unsupported","EDA personal-team inventory is invalid or exceeds the limit");
const namedPersonal=teams.filter(team=>["个人","personal"].includes(String(team?.name??"").toLowerCase())&&
  typeof team?.uuid==="string"&&team.uuid);
const userTeam=teams.filter(team=>team?.uuid===user.uuid);
const personalTeams=namedPersonal.length===1?namedPersonal:userTeam;
if(personalTeams.length!==1)
  return fail("unavailable","EDA did not identify exactly one personal project owner without selecting another team",
    {team_count:teams.length,named_personal_count:namedPersonal.length,user_uuid_team_match_count:userTeam.length});
const projectUuids=await api.dmt_Project.getAllProjectsUuid(personalTeams[0].uuid);
if(!Array.isArray(projectUuids)||projectUuids.length>512||projectUuids.some(uuid=>typeof uuid!=="string"))
  return fail("unsupported","Personal project index is invalid or exceeds 512 entries");
for(const projectUuid of projectUuids){
  const summary=await api.dmt_Project.getProjectInfo(projectUuid);
  if(!summary)return fail("incomplete","A personal project summary is unavailable; duplicate absence cannot be confirmed");
  if(summary.name===projectSlug||summary.friendlyName===friendlyName)
    return fail("target_mismatch","The exact local G0 import project name already exists",
      {project_slug:projectSlug,existing_project_uuid:summary.uuid??projectUuid});
}
let file;
try{file=await api.sys_FileSystem.readFileFromFileSystem(sourcePath);}
catch(error){return fail("unavailable","EDA could not read the isolated EPRO2 archive",{error_name:error?.name??null});}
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
    {importOption:"ImportDocument",associateFootprint:true,associate3DModel:false},
    {operation:"New Project",newProjectOwnerTeamUuid:personalTeams[0].uuid,
     newProjectName:projectSlug,newProjectFriendlyName:friendlyName});
}catch(error){
  return fail("outcome_unknown","EDA import call failed after submission; query the exact project name before any retry",
    {source_sha256:sourceSha256,project_slug:projectSlug,source_project_may_exist:true,
     error_name:error?.name??null,error_message:String(error?.message??error).slice(0,240)});
}
if(!imported||typeof imported.uuid!=="string"||!imported.uuid)
  return fail("outcome_unknown","EDA returned no project UUID after import submission; do not retry without a lookup",
    {source_sha256:sourceSha256,project_slug:projectSlug,source_project_may_exist:true,
     import_return_type:typeof imported,returned_object_keys:imported&&typeof imported==="object"?Object.keys(imported).slice(0,32):[],
     submitted_file_name:typeof file.name==="string"?file.name:null,submitted_file_type:typeof file.type==="string"?file.type:null,
     submitted_file_bytes:file.size,project_slug:projectSlug});
let opened=false,ready=false,observedProject=null,boards=null;
try{
  opened=await api.dmt_Project.openProject(imported.uuid)===true;
  if(opened)ready=await api.dmt_Project.waitForReady(imported.uuid,60000)===true;
  if(ready){observedProject=await api.dmt_Project.getCurrentProjectInfo();boards=await api.dmt_Board.getAllBoardsInfo();}
}catch(error){
  return fail("partial","New account project was created but Board associations could not be read",
    {source_sha256:sourceSha256,project_slug:projectSlug,project_uuid:imported.uuid,
     project_created:true,opened,ready,error_name:error?.name??null});
}
if(!opened||!ready||observedProject?.uuid!==imported.uuid||!Array.isArray(boards)||boards.length===0||boards.length>64||
   boards.some(board=>board?.parentProjectUuid!==imported.uuid||!board?.pcb?.uuid||!board?.schematic?.uuid))
  return fail("partial","New account project did not open with complete Board→PCB/SCH associations",
    {source_sha256:sourceSha256,project_slug:projectSlug,project_uuid:imported.uuid,
     project_created:true,opened,ready,observed_project_uuid:observedProject?.uuid??null,
     board_count:Array.isArray(boards)?boards.length:null});
return {ok:true,status:"new_user_project_created",cloud_upload:true,source_files_are_user_authorized:true,
  editor_version:api.sys_Environment.getEditorCurrentVersion(),project_uuid:imported.uuid,
  project_name:imported.name??null,friendly_name:imported.friendlyName??friendlyName,
  project_slug:projectSlug,source_sha256:sourceSha256,
  boards:boards.map(board=>({board_name:board.name,pcb_uuid:board.pcb.uuid,
    schematic_uuid:board.schematic.uuid,schematic_page_count:Array.isArray(board.schematic.page)?board.schematic.page.length:null})),
  limitation:"This imported archive is an isolated account-project copy. Schematic-derived Board creation, physical Pin/Pad/Net comparison, device-library Pin→Pad mapping, save/reopen and editability still require separate verification."};
