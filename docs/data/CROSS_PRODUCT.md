# Seeing the three products side by side, without joining people

**Status 2026-12-30: proposed, not built.** Read this before adding any model that reads more than one product.

## What exists (checked 2026-12-30)

| Product | Warehouse code | Where it builds | State |
|---|---|---|---|
| Retail | this repo, `dataform/` | `gtm-5vw2v855-zgezz`: `ssc_retail_*` | built by hand from compiled SQL; source is synthetic |
| Home Discovery | Home repo, `warehouse/` | `gtm-5vw2v855-zgezz`: `homes_*` | built 2026-12-22 from public listing data |
| Finance | Finance repo, `warehouse/` | its own project: `finance_*` | compiles; nothing deployed; no event has been sent |

**Finance models are not added here.** They already exist in the Finance repo, which decided that Finance has its own project and "shares no table with another brand". Building them again here would be the overlap you said to avoid.

## The rules

1. **Days, never people.**
   - A cross-product model joins on the local day (Africa/Johannesburg) and the product name, nothing else.
   - The products' keys differ on purpose: the shop's `customer_key`, Finance's `user_key`, Home's anonymous sessions. No model maps one to another.
   - Linking one person across products would need that person's consent for that purpose, which no product asks for today.
2. **Marts only.** It reads `ssc_retail_marts`, `homes_marts` and `finance_marts`. It never reads raw or core. In the Finance project it needs `dataViewer` on `finance_marts` alone, granted by the Finance owner.
3. **Small numbers hidden.** Any count under 5 becomes NULL, as on the dashboards (`ANALYTICS_PLATFORM.md` §2).
4. **Its own namespace:** `ssc_group_marts`, tables `group_*`, built by its own Dataform project and its own `group-dataform-runner`, which can read the three marts and write only there. The product builds stay as they are: each `check_dataform` rejects a ref outside its own namespace.
5. **Real data only, and only once there is enough of it.**
   - Retail's source is synthetic and Finance has no data. A correlation of synthetic sales with real listings would be a made-up finding.
   - Each product's mart carries `data_class`; the group model refuses `synthetic`.
   - As a starting rule, wait for 8 weeks of real data in at least two products. Before then, a correlation is noise.

## The first model, when the rules can be met

`group_daily_activity`: one row per day and product.

| Column | From |
|---|---|
| `activity_date` | each mart's own day |
| `product` | `retail`, `homes`, `finance` |
| `sessions` | Retail `retail_daily_funnel`; Finance `finance_daily`; Home: its marts describe listings, not visitors, so NULL until Home has usage events |
| `activations` | Retail first orders; Finance `statement_saved`; Home NULL |
| `conversions` | Retail paid orders; Finance none (it records no outcome yet); Home NULL |

It shows whether the products move together: for example, shop visits rising in weeks when Home budget use rises. It cannot say who did both, by design.

## Decisions needed
1. ~~Delete the empty `ssc_finance_*` datasets~~: done 2026-12-30. Still open: confirm Finance gets its own project (the Finance runbook, step 0).
2. Does each product's consent wording cover counts being shown next to the other products'? Counts carry no keys, but the wording is yours to confirm.
3. **Vela AI is Botlhale's conversation-analytics product** (spec read 2026-12-30; `docs/assistant/REAL_USER_TESTING.md`, Phase 4). It analyses conversations; it doesn't read our warehouse. If its scores come back to us, they land in each product's own raw dataset, tagged by product, never by person. The Finance repo's "Bohlale AI" line probably means the same company; not confirmed.
