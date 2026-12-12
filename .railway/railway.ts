import { defineRailway, project, service, volume } from "railway/iac";

export default defineRailway((ctx) => {
  const region = "us-west2";
  const data = volume("hub-data", { region, sizeMB: 512 });
  const coordinator = service("coordinator", {
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    start: "/app/.venv/bin/hub serve",
    replicas: { [region]: 1 },
    healthcheck: "/api/health",
    healthcheckTimeout: 90,
    env: {
      HACKATHON_DB: "/data/hub.sqlite3",
      HACKATHON_HOST: "0.0.0.0",
      HACKATHON_ALLOWED_HOSTS: "healthcheck.railway.app",
      PORT: "8000",
      RAILWAY_RUN_UID: "0",
    },
    volumeMounts: { "/data": data },
  });

  return project(ctx.projectName, { resources: [coordinator, data] });
});
