import bcrypt from "bcryptjs";
import jwt from "jsonwebtoken";
import prisma from "../prisma";
import { HttpError } from "../utils/HttpError";

// ─── Types ────────────────────────────────────────────────────────────────────

export interface RegisterInput {
  email: string;
  password: string;
  displayName: string;
}

export interface LoginInput {
  email: string;
  password: string;
}

export interface AuthPayload {
  token: string;
  user: {
    id: string;
    email: string;
    displayName: string;
    createdAt: Date;
  };
}

// ─── Helpers ──────────────────────────────────────────────────────────────────

function signToken(userId: string): string {
  const secret = process.env.JWT_SECRET;
  if (!secret) throw new Error("JWT_SECRET is not set");

  return jwt.sign({ userId }, secret, { expiresIn: "7d" });
}

// ─── Service ──────────────────────────────────────────────────────────────────

export const AuthService = {
  async register(input: RegisterInput): Promise<AuthPayload> {
    const { email, password, displayName } = input;

    // 1. Check if email already taken
    const existing = await prisma.user.findUnique({ where: { email } });
    if (existing) {
      throw new HttpError(409, "An account with this email already exists");
    }

    // 2. Hash password
    const passwordHash = await bcrypt.hash(password, 10);

    // 3. Create user
    const user = await prisma.user.create({
      data: { email, passwordHash, displayName },
      select: { id: true, email: true, displayName: true, createdAt: true },
    });

    // 4. Sign and return token
    const token = signToken(user.id);
    return { token, user };
  },

  async login(input: LoginInput): Promise<AuthPayload> {
    const { email, password } = input;

    // 1. Find user — use a vague error to avoid leaking whether email exists
    const user = await prisma.user.findUnique({ where: { email } });
    if (!user) {
      throw new HttpError(401, "Invalid email or password");
    }

    // 2. Verify password
    const valid = await bcrypt.compare(password, user.passwordHash);
    if (!valid) {
      throw new HttpError(401, "Invalid email or password");
    }

    // 3. Sign and return token
    const token = signToken(user.id);
    return {
      token,
      user: {
        id: user.id,
        email: user.email,
        displayName: user.displayName,
        createdAt: user.createdAt,
      },
    };
  },

  async me(userId: string) {
    const user = await prisma.user.findUnique({
      where: { id: userId },
      select: { id: true, email: true, displayName: true, createdAt: true },
    });

    if (!user) throw new HttpError(404, "User not found");
    return user;
  },
};
