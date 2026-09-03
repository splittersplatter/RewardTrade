import { Router } from "express";
import { CurrencyController } from "../controllers/currency.controller";
import { asyncHandler } from "../utils/asyncHandler";

const router = Router();

// All currency routes are public (no auth needed — anyone can browse available currencies)

// GET /api/currencies
router.get("/", asyncHandler(CurrencyController.list));

// GET /api/currencies/pairs
router.get("/pairs", asyncHandler(CurrencyController.listPairs));

// GET /api/currencies/rates
router.get("/rates", asyncHandler(CurrencyController.listRates));

// GET /api/currencies/:id
router.get("/:id", asyncHandler(CurrencyController.getById));

export default router;
