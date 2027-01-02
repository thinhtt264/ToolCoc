import { resolve } from "node:path";
import { readChangelog } from "./changelog";
import { releaseTag } from "./release-win";

const HEADING_PATTERN = /^## (.+)$/gm;
const SENT_PATTERN = /<!-- discord:\d+ -->/;
const MESSAGE_ID_PATTERN = /^\d+$/;
const WEBHOOK_PATTERN = /^https:\/\/discord\.com\/api\/(?:v\d+\/)?webhooks\/\d+\/[\w.-]+$/;
const WEBHOOK_TIMEOUT_MS = 15_000;

export function discordPayload(version: string, notes: string, url: string) {
  let description = notes.replace(HEADING_PATTERN, "**$1**");
  if (description.length > 4096) {
    const link = `\n\n[Xem toàn bộ thay đổi](${url})`;
    const excerpt = description.slice(0, 4096 - link.length - 1);
    const end = excerpt.lastIndexOf("\n");
    description = (end > 0 ? excerpt.slice(0, end) : excerpt.toWellFormed()) + "…" + link;
  }
  return {
    allowed_mentions: { parse: [] },
    embeds: [{
      title: `🚀 GameTool v${version} đã sẵn sàng!`,
      url, description, color: 0x2ecc71,
      footer: { text: version === "2.0.0"
        ? "Nhấn vào tiêu đề để tải GameToolSetup.exe trong mục Assets."
        : "Mở lại GameTool và chọn cập nhật khi có thông báo." },
    }],
  };
}

export async function notifyRelease({
  version, notes, sha, release, webhook, save, send = fetch,
}: {
  version: string;
  notes: string;
  sha: string;
  release: { targetCommitish: string; body: string; url: string };
  webhook: string;
  save: (body: string) => void;
  send?: (request: Request) => Promise<Response>;
}) {
  if (release.targetCommitish !== sha) throw new Error("Release commit mismatch");
  if (SENT_PATTERN.test(release.body)) {
    console.log(`Already announced v${version}`);
    return;
  }
  if (release.body.includes("<!-- discord:pending -->")) {
    throw new Error("Check Discord and resolve the pending marker in GitHub Release notes before retrying");
  }
  if (!WEBHOOK_PATTERN.test(webhook)) throw new Error("Missing or invalid DISCORD_WEBHOOK_URL");
  const request = new Request(`${webhook}?wait=true`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(discordPayload(version, notes, release.url)),
    redirect: "error",
    signal: AbortSignal.timeout(WEBHOOK_TIMEOUT_MS),
  });

  // Preserve hand-edited notes when backfilling a release from the old workflow.
  const original = release.body;
  const body = !original || original === `Windows installer for commit ${sha}.`
    ? notes : original.trimEnd();
  // The workflow serializes senders. Keep this reservation on an ambiguous failure
  // so a timeout or interrupted job can't silently duplicate the announcement.
  save(`${body}\n\n<!-- discord:pending -->`);
  const response = await send(request).catch(() => {
    throw new Error("Discord delivery uncertain. Check the channel before retrying");
  });
  if (!response.ok) {
    if (response.status >= 400 && response.status < 500) save(original);
    throw new Error(`Discord webhook returned HTTP ${response.status}`);
  }
  const result = await response.json().catch(() => null);
  if (typeof result?.id !== "string" || !MESSAGE_ID_PATTERN.test(result.id)) {
    throw new Error("Discord did not confirm a message ID");
  }
  save(`${body}\n\n<!-- discord:${result.id} -->`);
  console.log(`Announced v${version}`);
}

function github(args: string[], input?: string) {
  const result = Bun.spawnSync(["gh", ...args], {
    stdin: input === undefined ? "ignore" : Buffer.from(input),
    stdout: "pipe", stderr: "pipe",
  });
  if (result.exitCode !== 0) throw new Error(result.stderr.toString());
  return result.stdout.toString().trim();
}

if (import.meta.main) {
  const { version, notes } = readChangelog(resolve(import.meta.dir, ".."));
  // A later build with the same version can be "latest" without being deployed.
  const sha = github(["api", `repos/{owner}/{repo}/git/ref/tags/v${version}`, "--jq", ".object.sha"]);
  const tag = releaseTag(version, sha);
  const release = JSON.parse(github(["release", "view", tag, "--json", "body,url,targetCommitish"]));
  await notifyRelease({
    version, notes, sha, release,
    webhook: process.env.DISCORD_WEBHOOK_URL?.trim() ?? "",
    save: body => github(["release", "edit", tag, "--notes-file", "-"], body),
  });
}
