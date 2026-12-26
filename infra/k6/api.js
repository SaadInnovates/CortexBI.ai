// Load test for the API's busiest read paths, through the web app's /api rewrite like a browser.
//
// Signs in once (sign-in is rate limited per IP), then each virtual user browses a workspace:
// workspace list, datasets, runs, one run's results, dashboards, unread alerts.
//
//   docker run --rm -i --network host -e BASE_URL=http://localhost:3000 \
//     -e EMAIL=you@example.com -e PASSWORD=... grafana/k6 run - < infra/k6/api.js
//
// On Docker Desktop (Windows/macOS) use BASE_URL=http://host.docker.internal:3000 without
// --network host. VUS and DURATION change the load (defaults: ramp to 20 users over 1m30s).
// Never point it at a deployment you don't own.

import http from "k6/http";
import { check, fail, group, sleep } from "k6";

const BASE = (__ENV.BASE_URL || "http://localhost:3000").replace(/\/$/, "");
const VUS = Number(__ENV.VUS || 20);
const HOLD = __ENV.DURATION || "1m";

export const options = {
  scenarios: {
    browse: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "15s", target: VUS },
        { duration: HOLD, target: VUS },
        { duration: "15s", target: 0 },
      ],
      gracefulRampDown: "10s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"], // under 1% errors
    "http_req_duration{kind:list}": ["p(95)<400"],
    "http_req_duration{kind:detail}": ["p(95)<800"], // a run's full results are the largest reply
    checks: ["rate>0.99"],
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "max"],
};

export function setup() {
  if (!__ENV.EMAIL || !__ENV.PASSWORD) fail("Set EMAIL and PASSWORD for an account with a workspace");
  const login = http.post(
    `${BASE}/api/v1/auth/login`,
    JSON.stringify({ email: __ENV.EMAIL, password: __ENV.PASSWORD }),
    { headers: { "Content-Type": "application/json", Origin: BASE } },
  );
  if (login.status !== 200) fail(`Sign-in failed: ${login.status} ${login.body}`);
  const cookie = Object.entries(login.cookies)
    .map(([name, values]) => `${name}=${values[0].value}`)
    .join("; ");
  const headers = { Cookie: cookie };

  const workspaces = http.get(`${BASE}/api/v1/workspaces`, { headers }).json();
  if (!workspaces.length) fail("The account has no workspace");
  const workspace = (__ENV.WORKSPACE_ID && workspaces.find((w) => w.id === __ENV.WORKSPACE_ID)) || workspaces[0];
  const runs = http.get(`${BASE}/api/v1/workspaces/${workspace.id}/runs`, { headers }).json();
  const run = runs.find((r) => r.status === "succeeded");
  return { cookie, workspaceId: workspace.id, runId: run ? run.id : null };
}

function get(path, data, kind) {
  const response = http.get(`${BASE}${path}`, {
    headers: { Cookie: data.cookie },
    tags: { kind, name: path.replace(/[0-9a-f-]{36}/g, ":id") },
  });
  check(response, { [`${kind} ${response.request.method} is 200`]: (r) => r.status === 200 });
  return response;
}

export default function (data) {
  const ws = `/api/v1/workspaces/${data.workspaceId}`;
  group("open the workspace", () => {
    get("/api/v1/workspaces", data, "list");
    get(`${ws}/datasets`, data, "list");
    get(`${ws}/alerts/unread`, data, "list");
  });
  sleep(1);
  group("look at analyses", () => {
    get(`${ws}/runs`, data, "list");
    if (data.runId) get(`${ws}/runs/${data.runId}`, data, "detail");
  });
  sleep(1);
  group("open dashboards", () => {
    get(`${ws}/dashboards`, data, "list");
  });
  sleep(1 + Math.random() * 2);
}
