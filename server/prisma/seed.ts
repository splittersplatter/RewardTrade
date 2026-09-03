import { PrismaClient } from "@prisma/client";
import bcrypt from "bcryptjs";

const prisma = new PrismaClient();

async function main() {
  console.log("🌱 Seeding database...\n");

  // ─── 1. Loyalty Currencies ───────────────────────────────────────────────
  console.log("Creating loyalty currencies...");

  const [airMiles, hotelPoints, cashbackPoints, retailRewards, travelCredits] =
    await Promise.all([
      prisma.loyaltyCurrency.upsert({
        where: { code: "AIRMILES" },
        update: {},
        create: { name: "Air Miles", code: "AIRMILES", isActive: true },
      }),
      prisma.loyaltyCurrency.upsert({
        where: { code: "HOTELPTS" },
        update: {},
        create: { name: "Hotel Points", code: "HOTELPTS", isActive: true },
      }),
      prisma.loyaltyCurrency.upsert({
        where: { code: "CASHBACK" },
        update: {},
        create: { name: "Cashback Points", code: "CASHBACK", isActive: true },
      }),
      prisma.loyaltyCurrency.upsert({
        where: { code: "RETAILRW" },
        update: {},
        create: { name: "Retail Rewards", code: "RETAILRW", isActive: true },
      }),
      prisma.loyaltyCurrency.upsert({
        where: { code: "TRVLCRED" },
        update: {},
        create: {
          name: "Travel Credits",
          code: "TRVLCRED",
          isActive: true,
        },
      }),
    ]);

  console.log(`  ✓ ${[airMiles, hotelPoints, cashbackPoints, retailRewards, travelCredits].length} currencies created\n`);

  // ─── 2. Exchange Rates ────────────────────────────────────────────────────
  // Rates are expressed as: 1 unit of fromCurrency = rate units of toCurrency
  console.log("Creating exchange rates...");

  const rateData = [
    { from: airMiles.id,       to: hotelPoints.id,    rate: "2.50" },
    { from: hotelPoints.id,    to: airMiles.id,        rate: "0.40" },
    { from: airMiles.id,       to: cashbackPoints.id,  rate: "1.20" },
    { from: cashbackPoints.id, to: airMiles.id,        rate: "0.83" },
    { from: airMiles.id,       to: travelCredits.id,   rate: "0.80" },
    { from: travelCredits.id,  to: airMiles.id,        rate: "1.25" },
    { from: hotelPoints.id,    to: cashbackPoints.id,  rate: "0.50" },
    { from: cashbackPoints.id, to: hotelPoints.id,     rate: "2.00" },
    { from: retailRewards.id,  to: cashbackPoints.id,  rate: "0.75" },
    { from: cashbackPoints.id, to: retailRewards.id,   rate: "1.33" },
  ];

  for (const r of rateData) {
    await prisma.exchangeRate.upsert({
      where: {
        fromCurrencyId_toCurrencyId: {
          fromCurrencyId: r.from,
          toCurrencyId: r.to,
        },
      },
      update: { rate: r.rate },
      create: {
        fromCurrencyId: r.from,
        toCurrencyId: r.to,
        rate: r.rate,
      },
    });
  }

  console.log(`  ✓ ${rateData.length} exchange rates created\n`);

  // ─── 3. Currency Pairs ────────────────────────────────────────────────────
  console.log("Creating currency pairs...");

  const pairData = [
    { from: airMiles.id,       to: hotelPoints.id    },
    { from: airMiles.id,       to: cashbackPoints.id  },
    { from: airMiles.id,       to: travelCredits.id   },
    { from: hotelPoints.id,    to: cashbackPoints.id  },
    { from: retailRewards.id,  to: cashbackPoints.id  },
  ];

  const pairs = [];
  for (const p of pairData) {
    const pair = await prisma.currencyPair.upsert({
      where: {
        fromCurrencyId_toCurrencyId: {
          fromCurrencyId: p.from,
          toCurrencyId: p.to,
        },
      },
      update: {},
      create: {
        fromCurrencyId: p.from,
        toCurrencyId: p.to,
      },
    });
    pairs.push(pair);
  }

  console.log(`  ✓ ${pairs.length} currency pairs created\n`);

  // ─── 4. Test Users ────────────────────────────────────────────────────────
  console.log("Creating test users...");

  const passwordHash = await bcrypt.hash("password123", 10);

  const [alice, bob] = await Promise.all([
    prisma.user.upsert({
      where: { email: "alice@test.com" },
      update: {},
      create: {
        email: "alice@test.com",
        passwordHash,
        displayName: "Alice",
      },
    }),
    prisma.user.upsert({
      where: { email: "bob@test.com" },
      update: {},
      create: {
        email: "bob@test.com",
        passwordHash,
        displayName: "Bob",
      },
    }),
  ]);

  console.log(`  ✓ 2 test users created`);
  console.log(`     alice@test.com / password123`);
  console.log(`     bob@test.com   / password123\n`);

  // ─── 5. Accounts (with starting balances) ─────────────────────────────────
  console.log("Creating accounts with starting balances...");

  const accountData = [
    // Alice's accounts
    { userId: alice.id, currencyId: airMiles.id,       balance: "10000" },
    { userId: alice.id, currencyId: hotelPoints.id,    balance: "5000"  },
    { userId: alice.id, currencyId: cashbackPoints.id, balance: "2500"  },
    // Bob's accounts
    { userId: bob.id,   currencyId: airMiles.id,       balance: "8000"  },
    { userId: bob.id,   currencyId: retailRewards.id,  balance: "3000"  },
    { userId: bob.id,   currencyId: travelCredits.id,  balance: "1500"  },
  ];

  for (const a of accountData) {
    await prisma.account.upsert({
      where: {
        userId_currencyId: {
          userId: a.userId,
          currencyId: a.currencyId,
        },
      },
      update: { balance: a.balance },
      create: a,
    });
  }

  console.log(`  ✓ ${accountData.length} accounts created\n`);

  // ─── Summary ──────────────────────────────────────────────────────────────
  console.log("─────────────────────────────────────────");
  console.log("✅ Seed complete!\n");
  console.log("Test credentials:");
  console.log("  alice@test.com / password123");
  console.log("  bob@test.com   / password123");
  console.log("─────────────────────────────────────────");
}

main()
  .catch((err) => {
    console.error("❌ Seed failed:", err);
    process.exit(1);
  })
  .finally(async () => {
    await prisma.$disconnect();
  });
