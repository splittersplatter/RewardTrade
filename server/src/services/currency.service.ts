import prisma from "../prisma";
import { HttpError } from "../utils/HttpError";

export const CurrencyService = {
  async listAll() {
    return prisma.loyaltyCurrency.findMany({
      where: { isActive: true },
      orderBy: { name: "asc" },
      select: {
        id: true,
        name: true,
        code: true,
        isActive: true,
        createdAt: true,
      },
    });
  },

  async findById(id: string) {
    const currency = await prisma.loyaltyCurrency.findUnique({
      where: { id },
      select: {
        id: true,
        name: true,
        code: true,
        isActive: true,
        createdAt: true,
      },
    });
    if (!currency) throw new HttpError(404, "Currency not found");
    return currency;
  },

  async listPairs() {
    return prisma.currencyPair.findMany({
      include: {
        fromCurrency: { select: { id: true, name: true, code: true } },
        toCurrency:   { select: { id: true, name: true, code: true } },
      },
      orderBy: { fromCurrency: { name: "asc" } },
    });
  },

  async listRates() {
    return prisma.exchangeRate.findMany({
      include: {
        fromCurrency: { select: { id: true, name: true, code: true } },
        toCurrency:   { select: { id: true, name: true, code: true } },
      },
      orderBy: { fromCurrency: { name: "asc" } },
    });
  },
};
