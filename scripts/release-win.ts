import { existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { readChangelog } from "./changelog";

const SHA_PATTERN = /^[a-f0-9]{40}$/i;

export function releaseTag(version: string, sha: string): string {
  if (!SHA_PATTERN.test(sha)) throw new Error("GITHUB_SHA must be a full commit SHA");
  return `v${version}-${sha.slice(0, 8)}`;
}

export function releaseCreateArgs(tag: string, sha: string): string[] {
  const version = tag.slice(1, tag.lastIndexOf("-"));
  return [
    "release", "create", tag, "dist/GameToolSetup.exe", "dist/GameToolUpdate.exe",
    "--target", sha,
    "--title", `GameTool v${version} (${sha.slice(0, 8)})`,
    "--notes-file", `changelogs/${version}.md`,
    "--latest",
  ];
}

if (import.meta.main) {
  const root = resolve(import.meta.dir, "..");
  if (!process.env.GH_TOKEN) throw new Error("GH_TOKEN is required to publish a release");
  const sha = process.env.GITHUB_SHA;
  if (!sha) throw new Error("GITHUB_SHA is required to publish a release");
  for (const file of ["GameToolSetup.exe", "GameToolUpdate.exe"]) {
    if (!existsSync(join(root, "dist", file))) {
      throw new Error(`${file} is missing; run bun run package:setup first`);
    }
  }
  const { version } = readChangelog(root);
  const tag = releaseTag(version, sha);
  const existing = Bun.spawnSync(["gh", "release", "view", tag], {
    cwd: root,
    stdout: "ignore",
    stderr: "ignore",
  });
  if (existing.exitCode === 0) {
    console.log(`Release ${tag} already exists`);
    process.exit(0);
  }
  const result = Bun.spawnSync(["gh", ...releaseCreateArgs(tag, sha)], {
    cwd: root,
    stdout: "inherit",
    stderr: "inherit",
  });
  if (result.exitCode !== 0) throw new Error(`gh release create exited with ${result.exitCode}`);
}
