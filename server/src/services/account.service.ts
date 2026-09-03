import prisma from "../prisma";
import { HttpError } from "../utils/HttpError";

export const AccountService = {
  async listForUser(userId: string) {
    return prisma.account.findMany({
      where: { userId },
      include: {
        currency: { select: { id: true, name: true, code: true } },
      },
      orderBy: { currency: { name: "asc" } },
    });
  },

  async getById(accountId: string, userId: string) {
    const account = await prisma.account.findUnique({
      where: { id: accountId },
      include: {
        currency: { select: { id: true, name: true, code: true } },
      },
    });

    if (!account) throw new HttpError(404, "Account not found");

    // Ensure the account belongs to the requesting user
    if (account.userId !== userId) {
      throw new HttpError(403, "You do not have access to this account");
    }

    return account;
  },

  async open(userId: string, currencyId: string) {
    // 1. Verify the currency exists and is active
    const currency = await prisma.loyaltyCurrency.findUnique({
      where: { id: currencyId },
    });

    if (!currency) throw new HttpError(404, "Currency not found");
    if (!currency.isActive) {
      throw new HttpError(400, "This currency is not currently active");
    }

    // 2. Check if user already has an account for this currency
    const existing = await prisma.account.findUnique({
      where: { userId_currencyId: { userId, currencyId } },
    });

    if (existing) {
      throw new HttpError(
        409,
        `You already have a ${currency.name} account`
      );
    }

    // 3. Create the account
    const account = await prisma.account.create({
      data: { userId, currencyId, balance: 0 },
      include: {
        currency: { select: { id: true, name: true, code: true } },
      },
    });

    return account;
  },

  async getLedger(accountId: string, userId: string) {
    // Verify ownership first
    await AccountService.getById(accountId, userId);

    return prisma.ledgerEntry.findMany({
      where: { accountId },
      orderBy: { createdAt: "desc" },
      take: 50, // last 50 entries
      select: {
        id: true,
        entryType: true,
        amount: true,
        balanceBefore: true,
        balanceAfter: true,
        createdAt: true,
        trade: {
          select: { id: true, status: true },
        },
      },
    });
  },
};
