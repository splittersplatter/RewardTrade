import { Request, Response, NextFunction } from "express";
import jwt from "jsonwebtoken";
import { HttpError } from "../utils/HttpError";

// Extend Express's Request type to carry the authenticated user's id
declare global {
  namespace Express {
    interface Request {
      user?: { id: string };
    }
  }
}

/**
 * Protects routes that require a valid JWT.
 * Attach to any router or individual route:
 *
 * @example
 *   router.get("/accounts", authenticate, asyncHandler(AccountController.list));
 */
export function authenticate(
  req: Request,
  _res: Response,
  next: NextFunction
): void {
  const authHeader = req.headers.authorization;

  if (!authHeader?.startsWith("Bearer ")) {
    return next(new HttpError(401, "Missing or malformed Authorization header"));
  }

  const token = authHeader.slice(7);
  const secret = process.env.JWT_SECRET;

  if (!secret) {
    console.error("JWT_SECRET is not set in environment variables");
    return next(new HttpError(500, "Internal server error"));
  }

  try {
    const payload = jwt.verify(token, secret) as { userId: string };
    req.user = { id: payload.userId };
    next();
  } catch {
    next(new HttpError(401, "Invalid or expired token"));
  }
}
