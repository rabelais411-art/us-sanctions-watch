// Cloudflare Workers Cron Trigger for rabelais411-art/us-sanctions-watch.
// 零外部依赖，既可直接粘贴到 Cloudflare 控制台网页编辑器，也可用 wrangler deploy 部署。
// 必需 Secret：GITHUB_TOKEN（仅勾选单仓库 Actions: Read and write 的 Fine-grained PAT）。

const DEFAULTS = {
  owner: "rabelais411-art",
  repo: "us-sanctions-watch",
  workflow: "monitor.yml",
  ref: "main",
};

const RETRY_DELAY_MS = 3000;

function resolveTarget(env) {
  return {
    owner: (env.GITHUB_OWNER || DEFAULTS.owner).trim(),
    repo: (env.GITHUB_REPO || DEFAULTS.repo).trim(),
    workflow: (env.GITHUB_WORKFLOW || DEFAULTS.workflow).trim(),
    ref: (env.GITHUB_REF || DEFAULTS.ref).trim(),
  };
}

function timingSafeEqual(a, b) {
  const enc = new TextEncoder();
  const left = enc.encode(a);
  const right = enc.encode(b);
  if (left.byteLength !== right.byteLength) return false;
  let diff = 0;
  for (let i = 0; i < left.byteLength; i++) {
    diff |= left[i] ^ right[i];
  }
  return diff === 0;
}

async function sleep(ms) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function dispatchWorkflow(env) {
  const token = (env.GITHUB_TOKEN || "").trim();
  if (!token) {
    throw new Error("Missing GITHUB_TOKEN secret in Cloudflare Worker settings");
  }

  const { owner, repo, workflow, ref } = resolveTarget(env);
  const url = `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions/workflows/${encodeURIComponent(workflow)}/dispatches`;
  const init = {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "sanctions-watch-cron-worker",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref }),
  };

  let lastError = null;
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      const response = await fetch(url, init);
      if (response.ok) {
        return { status: response.status, attempt, target: `${owner}/${repo}@${ref}/${workflow}` };
      }
      const body = (await response.text()).slice(0, 300);
      lastError = new Error(`GitHub dispatch failed (${response.status}): ${body}`);
      if (attempt < 2 && (response.status === 429 || response.status >= 500)) {
        await sleep(RETRY_DELAY_MS);
        continue;
      }
      throw lastError;
    } catch (error) {
      lastError = error instanceof Error ? error : new Error(String(error));
      if (attempt < 2 && !lastError.message.startsWith("GitHub dispatch failed (4")) {
        await sleep(RETRY_DELAY_MS);
        continue;
      }
      throw lastError;
    }
  }
  throw lastError;
}

export default {
  async scheduled(controller, env, ctx) {
    const result = await dispatchWorkflow(env);
    console.log(
      JSON.stringify({
        event: "workflow_dispatch_ok",
        cron: controller.cron,
        scheduledTime: new Date(controller.scheduledTime).toISOString(),
        ...result,
      })
    );
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/health")) {
      const target = resolveTarget(env);
      return Response.json({
        ok: true,
        service: "sanctions-watch-trigger",
        workflow: `${target.owner}/${target.repo}/${target.workflow}@${target.ref}`,
        tokenConfigured: Boolean((env.GITHUB_TOKEN || "").trim()),
      });
    }

    if (request.method === "POST" && url.pathname === "/trigger") {
      const expected = (env.TRIGGER_KEY || "").trim();
      const auth = request.headers.get("Authorization") || "";
      if (!expected || !auth.startsWith("Bearer ") || !timingSafeEqual(auth.slice(7), expected)) {
        return Response.json({ ok: false, error: "Forbidden" }, { status: 403 });
      }
      try {
        const result = await dispatchWorkflow(env);
        return Response.json({ ok: true, ...result });
      } catch (error) {
        return Response.json(
          { ok: false, error: error instanceof Error ? error.message : String(error) },
          { status: 502 }
        );
      }
    }

    return new Response("Not Found", { status: 404 });
  },
};
