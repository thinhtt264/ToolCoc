import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { packageVersion } from "./version";

export function readChangelog(root: string) {
  const version = packageVersion(root);
  const file = resolve(root, "changelogs", `${version}.md`);
  const notes = readFileSync(file, "utf8").replaceAll("\r\n", "\n").trim();
  if (!notes) throw new Error(`Empty changelog: ${file}`);
  return { version, notes };
}

if (import.meta.main) {
  const { version, notes } = readChangelog(resolve(import.meta.dir, ".."));
  console.log(`GameTool v${version}\n\n${notes}`);
}
