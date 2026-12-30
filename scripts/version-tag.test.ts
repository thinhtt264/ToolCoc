import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { deployWorkflowArgs, versionTag } from "./version-tag";
import { innoArgs } from "./package-setup";

test("version tag uses the release version without commit suffix", () => {
  expect(versionTag("2.0.1")).toBe("v2.0.1");
  expect(() => versionTag("2.0.1-beta")).toThrow();
});

test("deploy dispatch checks out the created version tag", () => {
  expect(deployWorkflowArgs("v2.0.1")).toEqual([
    "workflow", "run", "deploy-update.yml", "--ref", "main", "-f", "version_tag=v2.0.1",
  ]);
});

test("installer passes the release version to Inno Setup", () => {
  const root = resolve(import.meta.dir, "..");
  expect(innoArgs(root, "ISCC.exe", "2.0.1")[1]).toBe("-dAppVersion=2.0.1");
  expect(readFileSync(resolve(root, "scripts", "game-tool.iss"), "utf8"))
    .toContain("AppVersion={#AppVersion}");
});
