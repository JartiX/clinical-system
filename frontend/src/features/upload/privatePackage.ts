import { sha256 } from "../../lib/format";

export const isPrivatePackage = (file: File) => /\.deidentified\.json$/i.test(file.name);

const safeName = /^(?:выписка|беседа родственника|беседа|консультация|осмотр психиатра|документ|анкета) [a-f0-9]{16}(?: \d{4}-\d\d-\d\d)?\.(?:csv|txt)$/;

/** До любого запроса собираем новые файлы только из подтверждённых полей. */
export async function readPrivatePackage(code: string, selected: File[]) {
  const invalid = new Error("Выберите неизменённый approved.deidentified.json для указанного кода пациента.");
  if (selected.length !== 1 || !isPrivatePackage(selected[0])) throw invalid;
  let packet;
  try {
    packet = JSON.parse(await selected[0].text());
  } catch {
    throw invalid;
  }
  if (
    packet?.version !== 1 || packet.code !== code || !/^[A-Za-z][A-Za-z0-9_-]{1,39}$/.test(code) ||
    !Array.isArray(packet.files) || !packet.files.length ||
    Object.keys(packet).sort().join() !== "approval,code,files,version"
  ) throw invalid;
  const entries: [string, string][] = [];
  const names = new Set<string>();
  for (const item of packet.files) {
    if (
      typeof item?.name !== "string" || !safeName.test(item.name) || names.has(item.name) ||
      typeof item.text !== "string" || !item.text.trim() || Object.keys(item).sort().join() !== "name,text"
    ) throw invalid;
    names.add(item.name);
    entries.push([item.name, item.text]);
  }
  const approval = await sha256(new File([JSON.stringify([1, code, entries])], "digest"));
  if (approval !== packet.approval) throw invalid;
  return { approval, files: entries.map(([name, text]) => new File([text], name)) };
}
