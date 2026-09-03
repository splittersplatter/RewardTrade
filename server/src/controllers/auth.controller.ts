import { Request, Response } from "express";
import { z } from "zod";
import { AuthService } from "../services/auth.service";
import { HttpError } from "../utils/HttpError";

// ─── Validation Schemas ───────────────────────────────────────────────────────

const registerSchema = z.object({
  email: z.string().email("Invalid email address"),
  password: z
    .string()
    .min(8, "Password must be at least 8 characters")
    .max(72, "Password must be under 72 characters"),
  displayName: z
    .string()
    .min(2, "Display name must be at least 2 characters")
    .max(50, "Display name must be under 50 characters")
    .trim(),
});

const loginSchema = z.object({
  email: z.string().email("Invalid email address"),
  password: z.string().min(1, "Password is required"),
});

// ─── Controller ───────────────────────────────────────────────────────────────

export const AuthController = {
  async register(req: Request, res: Response): Promise<void> {
    const result = registerSchema.safeParse(req.body);
    if (!result.success) {
      const message = result.error.errors[0].message;
      throw new HttpError(400, message);
    }

    const payload = await AuthService.register(result.data);
    res.status(201).json(payload);
  },

  async login(req: Request, res: Response): Promise<void> {
    const result = loginSchema.safeParse(req.body);
    if (!result.success) {
      const message = result.error.errors[0].message;
      throw new HttpError(400, message);
    }

    const payload = await AuthService.login(result.data);
    res.json(payload);
  },

  async me(req: Request, res: Response): Promise<void> {
    // req.user is set by the authenticate middleware
    const user = await AuthService.me(req.user!.id);
    res.json(user);
  },
};
