import { Request, Response } from "express";
import { CurrencyService } from "../services/currency.service";

export const CurrencyController = {
  async list(_req: Request, res: Response): Promise<void> {
    const currencies = await CurrencyService.listAll();
    res.json(currencies);
  },

  async getById(req: Request, res: Response): Promise<void> {
    const currency = await CurrencyService.findById(req.params.id);
    res.json(currency);
  },

  async listPairs(_req: Request, res: Response): Promise<void> {
    const pairs = await CurrencyService.listPairs();
    res.json(pairs);
  },

  async listRates(_req: Request, res: Response): Promise<void> {
    const rates = await CurrencyService.listRates();
    res.json(rates);
  },
};
