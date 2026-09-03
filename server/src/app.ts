import express, { Application, Request, Response, NextFunction } from "express";
import cors from "cors";
import { HttpError } from "./utils/HttpError";
import authRouter from "./routes/auth.routes";
import currencyRouter from "./routes/currency.routes";
import accountRouter from "./routes/account.routes";

export function createApp(): Application {
  const app = express();

  // ─── Global Middleware ────────────────────────────────────────────────────
  app.use(cors());
  app.use(express.json());

  // ─── Health Check ─────────────────────────────────────────────────────────
  app.get("/health", (_req: Request, res: Response) => {
    res.json({ status: "ok", timestamp: new Date().toISOString() });
  });

  // ─── API Routes (add here as you build them) ──────────────────────────────
  app.use("/api/auth",         authRouter);
  app.use("/api/currencies",   currencyRouter);
  app.use("/api/accounts",     accountRouter);
  // app.use("/api/trades",     tradesRouter);

  // ─── 404 Handler ─────────────────────────────────────────────────────────
  app.use((_req: Request, res: Response) => {
    res.status(404).json({ error: "Route not found" });
  });

  // ─── Global Error Handler ─────────────────────────────────────────────────
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (err instanceof HttpError) {
      return res.status(err.statusCode).json({ error: err.message });
    }

    console.error("[Unhandled Error]", err);
    return res.status(500).json({ error: "Internal server error" });
  });

  return app;
}
