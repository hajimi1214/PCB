// Return bounded native netlist bytes for local hash-checked persistence.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["sys_FileManager","getDocumentSource"],
  ["pcb_ManufactureData","getNetlistFile"],["sch_ManufactureData","getNetlistFile"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const validUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
if(!validUuid(a.expected_project_uuid)||!validUuid(a.expected_document_uuid)||!validUuid(a.pcb_uuid))
  return fail("rejected","Exact project and associated PCB identities are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.expected_document_uuid||
   focused?.parentProjectUuid!==project.uuid||![1,3].includes(focused?.documentType))
  return fail("target_mismatch","The exact project PCB or one of its schematic pages must be focused");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64)return fail("unsupported","Board inventory is invalid or exceeds 64 entries");
const matches=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid);
if(matches.length!==1||!matches[0].schematic?.uuid)
  return fail("target_mismatch","The PCB must be uniquely associated with one Board and schematic");
const board=matches[0];
const isPcb=focused.documentType===3&&focused.uuid===board.pcb.uuid;
const isBoardPage=focused.documentType===1&&(board.schematic.page||[]).some(page=>page?.uuid===focused.uuid);
if(!isPcb&&!isBoardPage)return fail("target_mismatch","The focused schematic page is not associated with this Board");
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>32*1024*1024)
    throw new Error("Document source is absent or exceeds 32 MiB");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,""),split=head.indexOf("||");
  if(split<0)throw new Error("Document source DOCHEAD delimiter is missing");
  const shell=JSON.parse(head.slice(0,split)),body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==focused.uuid)throw new Error("Document source UUID differs from focused target");
  delete body.client;delete body.updateTime;delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${newline<0?"":source.slice(newline)}`;
};
const sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource());
const group=isPcb?"pcb_ManufactureData":"sch_ManufactureData";
let file;
try{file=await api[group].getNetlistFile(undefined,"JLCEDA");}
catch(error){return fail("unavailable","Native JLCEDA netlist export failed before bytes were read",{error_name:error?.name??null});}
if(!file||typeof file.arrayBuffer!=="function"||!Number.isInteger(file.size)||file.size<=0||file.size>4*1024*1024)
  return fail("unsupported","Native netlist is absent or exceeds the 4 MiB capture limit",{byte_length:file?.size??null});
const buffer=await file.arrayBuffer();
if(!(buffer instanceof ArrayBuffer)||buffer.byteLength!==file.size)
  return fail("unsupported","Native netlist byte length differs from the EDA File size");
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
const sourceAfter=stableSource(await api.sys_FileManager.getDocumentSource());
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==focused.uuid||
   focusAfter?.parentProjectUuid!==project.uuid||sourceAfter!==sourceBefore)
  return fail("target_mismatch","Project, focus or source changed during native netlist capture");
if(typeof globalThis.crypto?.subtle?.digest!=="function"||typeof globalThis.btoa!=="function")
  return fail("unsupported","SHA-256 or bounded Base64 transfer is unavailable");
const hash=await globalThis.crypto.subtle.digest("SHA-256",buffer);
const sha256=Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,"0")).join("");
const sourceHash=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(sourceBefore));
const sourceSha256=Array.from(new Uint8Array(sourceHash),byte=>byte.toString(16).padStart(2,"0")).join("");
const bytes=new Uint8Array(buffer);let binary="";const chunkSize=0x8000;
for(let offset=0;offset<bytes.length;offset+=chunkSize)
  binary+=String.fromCharCode(...bytes.subarray(offset,Math.min(offset+chunkSize,bytes.length)));
return {ok:true,status:"observed",read_only:true,kind:isPcb?"pcb":"schematic",project_uuid:project.uuid,
  board_name:board.name,pcb_uuid:board.pcb.uuid,schematic_uuid:board.schematic.uuid,
  document_uuid:focused.uuid,units:isPcb?"mil":"10mil",captured_at_utc:new Date().toISOString(),
  source_document_sha256:sourceSha256,
  editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
  native_netlist:{format:"JLCEDA",bytes:buffer.byteLength,sha256,bytes_base64:globalThis.btoa(binary)},
  limitation:"Native declarations only. This capture does not compare schematic and PCB or verify physical copper connectivity."};
