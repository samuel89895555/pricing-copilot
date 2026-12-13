---
doc_id: POL-004
title: Price consistency inside a product range
owner: Central Pricing
updated: 2026-05-30
countries: ALL
audience: country_analyst, pricing_manager, central_pricing
---

# Price consistency inside a product range

This document is fictional and exists only to demonstrate the prototype.

Customers compare products that sit next to each other in the catalogue. Prices
inside one range must therefore follow a logical order.

## Rules

1. **A kit must cost less than the sum of its separate parts.** The kit price
   should sit between 80% and 95% of the sum of the parts. A kit that costs
   more than the sum of its parts is always an error.
2. **A single accessory must never cost more than the kit it belongs to.**
3. **A larger or stronger variant must not be cheaper than a smaller one**, for
   example a 20 m cable must not be cheaper than a 10 m cable of the same type.
4. **Across tiers, the price order must follow the tier order**: Genuine at the
   top, then A-brand, then Third party, then Own brand. An own brand product
   priced above the A-brand equivalent is an error.

## Checking

The range consistency check runs monthly. Every breach must be either corrected
or recorded with a reason before the monthly pricing review.
