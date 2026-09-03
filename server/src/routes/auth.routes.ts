import { Router } from "express";
import { AuthController } from "../controllers/auth.controller";
import { authenticate } from "../middleware/authenticate";
import { asyncHandler } from "../utils/asyncHandler";

const router = Router();

// POST /api/auth/register
router.post("/register", asyncHandler(AuthController.register));

// POST /api/auth/login
router.post("/login", asyncHandler(AuthController.login));

// GET /api/auth/me  (protected)
router.get("/me", authenticate, asyncHandler(AuthController.me));

export default router;
