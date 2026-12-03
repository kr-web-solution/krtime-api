/**
 * k6 smoke / burst — Phase 7 gate.
 *
 * k6 run -e BASE_URL=http://127.0.0.1:8010 infra/load/k6-smoke.js
 */
import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  scenarios: {
    steady: {
      executor: "constant-vus",
      vus: 20,
      duration: "1m",
      exec: "steady",
    },
    burst: {
      executor: "shared-iterations",
      vus: 50,
      iterations: 50,
      maxDuration: "60s",
      exec: "burst",
      startTime: "10s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
    http_req_duration: ["p(95)<2000"],
  },
};

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8010";

export function steady() {
  const res = http.get(`${BASE}/health/live`);
  check(res, { "live 200": (r) => r.status === 200 });
  sleep(0.5);
}

export function burst() {
  const res = http.get(`${BASE}/health/ready`);
  check(res, { "ready ok-or-degraded": (r) => r.status === 200 || r.status === 503 });
}
