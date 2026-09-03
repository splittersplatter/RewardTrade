import { Request, Response } from "express";
import { z } from "zod";
import { AccountService } from "../services/account.service";
import { HttpError } from "../utils/HttpError";

const openAccountSchema = z.object({
  currencyId: z.string().uuid("Invalid currency ID"),
});

export const AccountController = {
  async list(req: Request, res: Response): Promise<void> {
    const accounts = await AccountService.listForUser(req.user!.id);
    res.json(accounts);
  },

  async getById(req: Request, res: Response): Promise<void> {
    const account = await AccountService.getById(
      req.params.id,
      req.user!.id
    );
    res.json(account);
  },

  async open(req: Request, res: Response): Promise<void> {
    const result = openAccountSchema.safeParse(req.body);
    if (!result.success) {
      throw new HttpError(400, result.error.errors[0].message);
    }

    const account = await AccountService.open(
      req.user!.id,
      result.data.currencyId
    );
    res.status(201).json(account);
  },

  async getLedger(req: Request, res: Response): Promise<void> {
    const entries = await AccountService.getLedger(
      req.params.id,
      req.user!.id
    );
    res.json(entries);
  },
};
