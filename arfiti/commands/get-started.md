---
name: get-started
description: Start with Arfiti - see where your account stands and choose a way in - set up your company, move your books from another system, or just look around - and Claude takes you down that path.
---

# Get started with Arfiti

Help me start with Arfiti. Change nothing in my account until I have chosen a way in and confirmed what you will do.

1. Call `get_onboarding(action="check_status")` and read the answer before saying anything about my account.

2. **If my account is set up** (`needs_onboarding: false`): tell me from the facts in the answer what my books hold now (`setup_info.entities`) and what `needs_attention` lists. Then ask what I want to do, and offer the optional `next_step_offers` I have not taken up. Do not offer setup again.

3. **If setup is under way** (the answer has `choices_waiting_confirmation` or `setup_started`, or a legal entity with open setup tasks): say where it stopped and continue it from the answer: show me `read_back` and wait for my reply, or run the next wave. If the answer says an owner or admin with access to every entity must continue, tell me that instead of running it. Do not start again.

4. **If my account is empty** (`has_legal_entity: false` and no `setup_started`): it was created when I signed in. Unless I already said what I want, offer me these three ways and let me choose:
   - **Set up my company.** Your books in Arfiti, from a few questions. Nothing is created until I confirm my answers.
   - **Move my books from another system.** Setup first, then the migration.
   - **Just looking.** Tell me what Arfiti does and what setup would ask. Nothing is written.

5. **Set up my company**: follow the onboarding procedure in the `arfiti-erp` skill (`procedures/onboarding.md`). Ask me the country and whether this is a new business or a move from another system first, then the chart of accounts, tax jurisdiction, fiscal-year start, VAT registration and the timezone my books use. Pass only my answers to `manage_onboarding(action="start", ...)`, show me its `read_back` and end your turn. After my yes, call `confirm_choices` with my reply in my words, then `run_wave` while runnable tasks remain. Report what the final answer says was created, as given, and make its optional offers.

6. **Move my books from another system**: ask which system and the last day its books cover. Offer my own chart of accounts (`custom`): a template chart cannot be replaced later. Set the fiscal-year start to my company's real financial year. Then set up as in step 5. When setup is done, continue with `/arfiti:start-migration`. It needs a trial balance at the cutoff, my open customer invoices and vendor bills, and the fixed asset register if I have one.

7. **Just looking**: explain in a few sentences what Arfiti does. I run the ledger, bills, invoices, bank, VAT and reports from this conversation; every write goes through approvals and leaves an audit trail; agents can process bills and receipts that arrive by email. Then say what setup would ask me (step 5). Write nothing and create no records to demonstrate. At the end, offer the other two ways.
