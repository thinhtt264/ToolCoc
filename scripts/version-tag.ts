import { resolve } from "node:path";
import { releaseTag } from "./release-win";
import { packageVersion, VERSION_PATTERN } from "./version";

export function versionTag(version: string): string {
  if (!VERSION_PATTERN.test(version)) throw new Error("Release version must be X.Y.Z");
  return `v${version}`;
}

export function deployWorkflowArgs(tag: string): string[] {
  return ["workflow", "run", "deploy-update.yml", "--ref", "main", "-f", `version_tag=${tag}`];
}

if (import.meta.main) {
  const root = resolve(import.meta.dir, "..");
  const sha = process.env.GITHUB_SHA;
  const repo = process.env.GITHUB_REPOSITORY;
  if (!process.env.GH_TOKEN || !sha || !repo) {
    throw new Error("GH_TOKEN, GITHUB_SHA and GITHUB_REPOSITORY are required");
  }
  const version = packageVersion(root);
  const tag = versionTag(version);
  const expectedRelease = releaseTag(version, sha);

  const published = Bun.spawnSync(["gh", "release", "view", expectedRelease, "--json", "tagName,targetCommitish"], {
    cwd: root,
    stdout: "pipe",
    stderr: "pipe",
  });
  if (published.exitCode !== 0) throw new Error(new TextDecoder().decode(published.stderr));
  const release = JSON.parse(new TextDecoder().decode(published.stdout));
  if (release.tagName !== expectedRelease || release.targetCommitish !== sha) {
    throw new Error(`GitHub Release does not match ${expectedRelease} at ${sha}`);
  }

  const current = Bun.spawnSync([
    "gh", "api", `repos/${repo}/git/ref/tags/${tag}`, "--jq", ".object.sha",
  ], { cwd: root, stdout: "pipe", stderr: "pipe" });
  if (current.exitCode === 0) {
    const existingSha = new TextDecoder().decode(current.stdout).trim();
    if (existingSha !== sha) {
      console.log(`${tag} already points to ${existingSha}; increase the app version to deploy this commit`);
      process.exit(0);
    }
  } else {
    const error = new TextDecoder().decode(current.stderr);
    if (!error.includes("HTTP 404")) throw new Error(error);
    const created = Bun.spawnSync([
      "gh", "api", `repos/${repo}/git/refs`, "-f", `ref=refs/tags/${tag}`, "-f", `sha=${sha}`,
    ], { cwd: root, stdout: "ignore", stderr: "pipe" });
    if (created.exitCode !== 0) throw new Error(new TextDecoder().decode(created.stderr));
    console.log(`Created ${tag} at ${sha}`);
  }

  const dispatched = Bun.spawnSync(["gh", ...deployWorkflowArgs(tag)], {
    cwd: root,
    stdout: "inherit",
    stderr: "inherit",
  });
  if (dispatched.exitCode !== 0) {
    throw new Error(`Could not start deploy workflow for ${tag}`);
  }
}
