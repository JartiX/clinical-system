import { useMutation, useQueryClient } from "@tanstack/react-query";
import { enc, http } from "../../api/client";
import { keys } from "../../api/queries";
import type { UploadResult } from "../../api/types";
import { readPrivatePackage } from "./privatePackage";

type UploadRequest = {
  code: string;
  files: File[];
  dataClass: string;
  aliases: string[];
  separate: string[];
  existing: boolean;
  revision?: string;
  aliasesRevision?: string;
};

export function useUploadFiles() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: UploadRequest) => {
      const form = new FormData();
      form.append("expected_existing", String(args.existing));
      if (args.dataClass === "deidentified") {
        const packet = await readPrivatePackage(args.code, args.files);
        packet.files.forEach((f) => form.append("files", f));
        form.append("privacy_approval", packet.approval);
      } else if (args.dataClass === "synthetic") {
        if (args.aliasesRevision) form.append("expected_aliases", args.aliasesRevision);
        if (!args.revision) throw new Error("Повторите проверку файлов перед загрузкой.");
        form.append("checked_revision", args.revision);
        args.files.forEach((f) => form.append("files", f));
        args.separate.forEach((name) => form.append("separate", name));
        args.aliases.forEach((name) => form.append("aliases", name));
      } else {
        throw new Error("Персональные данные обрабатываются только локально.");
      }
      form.append("data_class", args.dataClass);
      return http.postForm<UploadResult>(`/api/patients/${enc(args.code)}/files`, form);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.patients });
      qc.invalidateQueries({ queryKey: ["patient"] });
      qc.invalidateQueries({ queryKey: ["document"] });
    },
  });
}
