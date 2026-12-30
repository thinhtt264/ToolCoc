import { expect, test } from "bun:test";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { findIscc, innoArgs } from "./package-setup";

test("installer compiler uses the repository setup script", () => {
  const args = innoArgs("C:\\project", "C:\\Inno Setup 6\\ISCC.exe", "9.8.7");
  expect(args[0]).toBe("C:\\Inno Setup 6\\ISCC.exe");
  expect(args[1]).toBe("-dAppVersion=9.8.7");
  expect(args[2]).toContain("game-tool.iss");
});

test("update compiler enables the update-only installer", () => {
  expect(innoArgs("C:\\project", "ISCC.exe", "9.8.7", true)).toEqual([
    "ISCC.exe", "-dAppVersion=9.8.7", "-dUpdateOnly=1", join("C:\\project", "scripts", "game-tool.iss"),
  ]);
});

test("installer compiler can be supplied through ISCC_PATH", () => {
  const temp = mkdtempSync(join(tmpdir(), "gametool-inno-"));
  const previous = process.env.ISCC_PATH;
  try {
    const compiler = join(temp, "ISCC.exe");
    writeFileSync(compiler, "test");
    process.env.ISCC_PATH = compiler;
    expect(findIscc()).toBe(compiler);
  } finally {
    if (previous === undefined) delete process.env.ISCC_PATH;
    else process.env.ISCC_PATH = previous;
    rmSync(temp, { recursive: true, force: true });
  }
});

test("installer copies onedir tree and only auto-launches after updater install", () => {
  const script = readFileSync(join(import.meta.dir, "game-tool.iss"), "utf8");
  expect(script).toContain('Source: "..\\dist\\GameTool\\*"');
  expect(script).toContain("recursesubdirs createallsubdirs");
  expect(script).toContain("PrivilegesRequired=lowest");
  expect(script).toContain("{localappdata}\\Programs\\GameTool");
  expect(script).toContain('Check: IsUpdaterInstall');
  expect(script).toContain('function InitializeSetup: Boolean;');
  expect(script).toContain('GameTool.ArtifactAdventure_is1');
  expect(script).toContain("WizardSilent and (ExpandConstant('{param:UPDATE|}') = '1')");
  expect(script).toContain("and FileExists(AddBackslash(InstallLocation) + 'GameTool.exe')");
});

test("an interrupted update preserves metadata needed by the previous executable", () => {
  const script = readFileSync(join(import.meta.dir, "game-tool.iss"), "utf8");
  const cleanup = script.split("[InstallDelete]")[1]?.split("[Files]")[0];
  expect(cleanup).not.toContain("gametool-*.dist-info");
});

test("installer removes retired Cozy Farm assets from the app directory", () => {
  const script = readFileSync(join(import.meta.dir, "game-tool.iss"), "utf8");
  const cleanup = script.split("[InstallDelete]")[1]?.split("[Files]")[0];
  expect(cleanup).toContain('Type: filesandordirs; Name: "{app}\\_internal\\assets\\cozy_farm"');
  expect(cleanup).toContain('Type: files; Name: "{app}\\_internal\\config\\cozy_farm.yaml"');
  expect(cleanup).not.toContain("{userappdata}");
});
