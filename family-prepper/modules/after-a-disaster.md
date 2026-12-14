# Module: After a disaster

Version: Prepper v1.3.5 (2026-12-14). Always on; used when a federal declaration (OpenFEMA) covers the county or the owner says something happened.

Source: Ready.gov Recovering from Disaster (https://www.ready.gov/recovering-disaster).

## Steps (in this order)
1. Safety first: family health and safety, then one step at a time. Follow local officials on when it's safe to return and what hazards to watch for. Stay away from downed power lines, and do not touch electrical equipment while standing in water (CDC; the `downed-lines` level step). Chain saw cleanup, for Serious and All in, is the `chain-saw` step. If `household.privateWell` is true, drink bottled water until the well is tested (the `well-water` step). If that field is missing, null, or false, do not bring the well step up.
2. Photos and a list of damage before cleanup. Save every receipt for repairs and cleanup.
3. Insurance: if you have it and have damage, file a claim with your insurer.
4. Uninsured damage: contact the local emergency management agency and tell local officials what you need.
5. Federal help when the county is declared: apply at https://www.disasterassistance.gov/ or the FEMA App. Application questions: FEMA Helpline 1-800-621-3362 or AskIA@fema.dhs.gov.
6. Immediate needs (food, shelter): local officials and voluntary organizations are usually best. 211 connects to local help. Open shelters: the American Red Cross Emergency app.
6a. Stress and grief are normal after a disaster. The Disaster Distress Helpline is free, 24/7: call or text 1-800-985-5990 (SAMHSA, https://www.samhsa.gov/find-help/helplines/disaster-distress-helpline).
7. Lost documents: FEMA's Replacing Vital Documents page.
8. Beware scams; the government will not contact you on social media about money (Ready.gov Financial Preparedness).

## The bot's part
- Checks OpenFEMA declarations for the county and links the declaration.
- Drafts the damage list from inventory and the binder checklist; never files anything.
- After supplies are used, plans restocking a little each week at the same pace as the starter list, never during a local shortage.
