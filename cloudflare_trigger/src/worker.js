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

export async function signDingTalkUrl(webhookUrl, secret, nowMs = Date.now()) {
  if (!secret) return webhookUrl;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]
  );
  const digest = await crypto.subtle.sign("HMAC", key, enc.encode(`${nowMs}\n${secret}`));
  const url = new URL(webhookUrl);
  url.searchParams.delete("timestamp");
  url.searchParams.delete("sign");
  url.searchParams.append("timestamp", String(nowMs));
  url.searchParams.append("sign", btoa(String.fromCharCode(...new Uint8Array(digest))));
  // Match Python urlencode (quote_plus) for existing query parameters too.
  url.search = url.searchParams.toString().replace(/%7E/g, "~").replace(/\*/g, "%2A");
  return url.href;
}

export function formatBeijingTime(date) {
  return new Date(date.getTime() + 8 * 3600000).toISOString().slice(0, 19).replace("T", " ");
}

function actionCard(env, title, lines) {
  const { owner, repo, workflow, ref } = resolveTarget(env);
  const path = [owner, repo, "actions", "workflows", workflow].map(encodeURIComponent).join("/");
  const text = [`### ${title}`, `目标工作流：${owner}/${repo}/${workflow}@${ref}`, ...lines].join("\n\n");
  return { msgtype: "actionCard", actionCard: {
    title, text, singleTitle: "查看 GitHub Actions", singleURL: `https://github.com/${path}`,
  } };
}

export function buildFailureAlertPayload(env, controller, error, now = new Date()) {
  const lines = [
    `北京时间：${formatBeijingTime(now)}`,
    `Cron：\`${controller?.cron || "unknown"}\``,
    `错误摘要：${dispatchSummary(error)}`,
  ];
  if (error.status === 401 || error.status === 403) {
    lines.push("请检查 GITHUB_TOKEN 是否过期或权限不足（Actions: Read and write）。");
  }
  lines.push("GitHub Actions 每 2 小时仍有一次定时兜底。");
  return actionCard(env, "⚠️【Cloudflare定时触发失败】", lines);
}

export function buildOpsTestPayload(env, now = new Date()) {
  return actionCard(env, "🔧【Cloudflare Worker运维告警测试】", [
    `北京时间：${formatBeijingTime(now)}`,
    "运维群通知已连通。本次测试未触发 GitHub 工作流。",
  ]);
}

export async function sendOpsAlert(env, payload) {
  const url = (env.DINGTALK_OPS_WEBHOOK_URL || "").trim();
  if (!url) return false;
  const signed = await signDingTalkUrl(url, (env.DINGTALK_OPS_WEBHOOK_SECRET || "").trim());
  const response = await fetch(signed, {
    method: "POST", redirect: "manual", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok || String((await response.json()).errcode) !== "0") {
    throw new Error("DingTalk rejected notification");
  }
  return true;
}

// Never forward upstream response bodies or arbitrary network exception messages.
function dispatchSummary(error) {
  if (Number.isInteger(error.status)) return `GitHub dispatch failed (HTTP ${error.status})`;
  if (error.missingToken) return "未配置 GITHUB_TOKEN";
  return "GitHub 请求失败，请检查网络连接。";
}

async function dispatchWorkflow(env) {
  const token = (env.GITHUB_TOKEN || "").trim();
  if (!token) {
    throw Object.assign(new Error("Missing GITHUB_TOKEN"), { missingToken: true });
  }

  const { owner, repo, workflow, ref } = resolveTarget(env);
  const url = `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/actions/workflows/${encodeURIComponent(workflow)}/dispatches`;
  const init = {
    method: "POST",
    redirect: "manual",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "sanctions-watch-cron-worker",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref }),
  };

  for (let attempt = 1; attempt <= 2; attempt++) {
    let response;
    try {
      response = await fetch(url, init);
    } catch {
      if (attempt === 2) throw new Error("GitHub dispatch network error");
      await sleep(RETRY_DELAY_MS);
      continue;
    }
    if (response.ok) {
      return { status: response.status, attempt, target: `${owner}/${repo}@${ref}/${workflow}` };
    }
    const status = response.status;
    if (attempt === 2 || (status !== 429 && status < 500)) {
      throw Object.assign(new Error(dispatchSummary({ status })), { status });
    }
    await sleep(RETRY_DELAY_MS);
  }
}

export default {
  async scheduled(controller, env, ctx) {
    let result;
    try {
      result = await dispatchWorkflow(env);
    } catch (error) {
      try {
        await sendOpsAlert(env, buildFailureAlertPayload(env, controller, error));
      } catch (alertError) {
        console.error("ops_alert_failed", alertError?.name || "Error");
      }
      throw error;
    }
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
        opsAlertConfigured: Boolean((env.DINGTALK_OPS_WEBHOOK_URL || "").trim()),
        opsAlertSigned: Boolean((env.DINGTALK_OPS_WEBHOOK_SECRET || "").trim()),
      });
    }

    if (request.method === "POST" && ["/trigger", "/test-ops"].includes(url.pathname)) {
      const expected = (env.TRIGGER_KEY || "").trim();
      const auth = request.headers.get("Authorization") || "";
      if (!expected || !auth.startsWith("Bearer ") || !timingSafeEqual(auth.slice(7), expected)) {
        return Response.json({ ok: false, error: "Forbidden" }, { status: 403 });
      }
      try {
        if (url.pathname === "/test-ops") {
          const sent = await sendOpsAlert(env, buildOpsTestPayload(env));
          if (!sent) {
            return Response.json({ ok: false, error: "Missing DINGTALK_OPS_WEBHOOK_URL" }, { status: 400 });
          }
          return Response.json({ ok: true, sent });
        }
        const result = await dispatchWorkflow(env);
        return Response.json({ ok: true, ...result });
      } catch (error) {
        return Response.json(
          { ok: false, error: url.pathname === "/test-ops" ? "DingTalk delivery failed" : dispatchSummary(error) },
          { status: 502 }
        );
      }
    }

    return new Response("Not Found", { status: 404 });
  },
};
