import { Router } from "express";
import { AccountController } from "../controllers/account.controller";
import { authenticate } from "../middleware/authenticate";
import { asyncHandler } from "../utils/asyncHandler";

const router = Router();

// All account routes are protected
router.use(authenticate);

// GET  /api/accounts           — list all accounts for logged-in user
router.get("/", asyncHandler(AccountController.list));

// POST /api/accounts           — open a new account in a currency
router.post("/", asyncHandler(AccountController.open));

// GET  /api/accounts/:id       — get a single account
router.get("/:id", asyncHandler(AccountController.getById));

// GET  /api/accounts/:id/ledger — get last 50 ledger entries for an account
router.get("/:id/ledger", asyncHandler(AccountController.getLedger));

export default router;
