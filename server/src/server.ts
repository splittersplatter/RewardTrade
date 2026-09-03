import { createApp } from "./app";
import prisma from "./prisma";

const PORT = Number(process.env.PORT) || 3001;

async function main() {
  // Verify DB connection before accepting traffic
  await prisma.$connect();
  console.log("✅ Database connected");

  const app = createApp();

  app.listen(PORT, () => {
    console.log(`🚀 Server running on http://localhost:${PORT}`);
    console.log(`   Environment : ${process.env.NODE_ENV ?? "development"}`);
    console.log(`   Health check: http://localhost:${PORT}/health`);
  });
}

main().catch((err) => {
  console.error("❌ Failed to start server:", err);
  process.exit(1);
});

// ─── Graceful Shutdown ────────────────────────────────────────────────────────
async function shutdown(signal: string) {
  console.log(`\n${signal} received — shutting down gracefully...`);
  await prisma.$disconnect();
  console.log("Database disconnected. Bye!");
  process.exit(0);
}

process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
