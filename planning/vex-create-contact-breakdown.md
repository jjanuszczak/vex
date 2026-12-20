# Create a Vex Contact

## Purpose

Create or update a business Contact in Vex from supplied evidence, enrich the record at the time of setup, and present the exact changes for approval before writing.

## When to use it

Use it when approved intake or a direct request identifies someone connected to the business, such as a potential customer, partner, or investor. It also applies when the person already exists in Vex and the new source adds useful information. Vex's `new contact` command is available for simple manual entry. The skill covers the research, identity checks, and relationship decisions that make setup time-consuming. Periodic refresh is a separate workflow.

## Inputs

| Input | Where it lives |
| --- | --- |
| Starting evidence | A selected Vex intake item approved for capture, with authorized access to its evidence. For direct requests, use the name and context, copied email or message, offline notes, or specific file supplied by the user. The person can be a sender, recipient, participant, or someone mentioned in the source. |
| Existing CRM context | The selected Vex vault. Search Contacts, Organizations, and other records that mention the person, including records that may help identify a path to reach them. |
| Private corroboration | Targeted read-only searches of the approved Gmail mailbox, approved calendars, and other intake sources once added and authorized. Search the connected Google Drive account, including files shared with the operator, through the supported GWS CLI when that access is available and authorized. |
| Public corroboration | Public web search, company sites, news, interviews, and LinkedIn or another accessible professional profile. |

Identify the target vault and starting evidence before proceeding. Keep private context within the approved processing and publication boundaries. Use public identifiers for external searches and keep private message and document contents out of search queries. Intake approval permits use of the selected source for review. The exact CRM changes require their own approval.

## Steps

1. Check why the person is relevant to the business. Start with the supplied evidence and identify the person the request concerns.
2. Search the selected vault for an existing Contact. Check email and mobile first, then full name and organization. Search other CRM records for references and corroborating context. Note any competing matches.
3. Draft the Contact fields from the supplied evidence and the existing record, if any. Capture the name, email addresses, mobile numbers, current job title and role, and known organizational affiliations. Leave missing details open while you research.
4. Search the approved inbox, calendars, connected Drive, and other available approved sources for this person. Look for alternate contact details, job titles, affiliations, and people who could help the operator reach or identify them.
5. Research the person on the public web. Check LinkedIn or another professional profile, company sites, and recent news. Look beyond the first results for relevant deals, board seats, interviews, public statements, and relevant personal details disclosed publicly. Record sources for material facts and flag uncertainty or conflicting dates.
6. Check which affiliations and associated people belong in the proposal. Link existing Organizations and related Contacts when the evidence supports the relationship. If a needed Organization is missing, use the planned organization creation skill to prepare a dependent proposal. For a relevant associate without a matching Contact, record the name and relationship in the notes with a source, subject to review.
7. Show the proposed Contact and any Organization changes together. Include the operation, exact changed fields and notes, source references, related people and the reason for each link, uncertain matches, and conflicting or sensitive details that need a decision. Wait for approval of the exact changes.
8. Apply the approved changes through Vex. Read back the saved records, verify the fields and links against the approval, and report the records created or updated and any unresolved details.

## Decisions

- If exactly one existing Contact matches an email address or mobile number, recommend updating that record. A matching mobile settles a middle-initial or alternate-email discrepancy. If exact identifiers point to different Contacts or the same identifier matches several records, show the conflict and ask who the source refers to.
- If the full name and organization match without an exact email or mobile match, propose the existing Contact update as the likely match and offer creation as an explicit alternative. Check name variants against the organization and corroborating sources such as LinkedIn or a company profile. The operator confirms the identity.
- If there is no existing match, propose a new Contact when the full name, business connection, and a source citation are available. Missing phone, email, or profile may remain blank. If the minimum evidence is missing, ask for it before proposing creation.
- If a source adds an alternate email or number, or gives a conflicting title or affiliation, show the old and new values with sources and let the operator decide what to retain or replace. Preserve stored values until the operator approves a change.
- If the evidence supports an affiliation with an existing Organization, propose a link. If it supports creating an Organization, show the dependent Contact and Organization changes in the same review. Ask the operator to resolve uncertain affiliations.
- If evidence supports an association with an existing Contact, propose the link and explain the relationship. Ask for confirmation when the association is uncertain. A reference to someone without a Vex record can go in the cited notes. Creating that person as a Contact requires a separate explicit decision.
- Include relevant personal emails and mobile numbers in the proposal. Exclude home addresses and off-the-record remarks. Clearly label relevant unverified claims in the Contact notes and identify them as unverified during review. Flag particularly sensitive material for an explicit inclusion decision before saving it.
- If an approved source is unavailable, say which search could not be completed and present the evidence actually found. The operator decides whether to accept the available proposal or wait for more research.

## Definition of done

- The review shows the exact Contact changes, any dependent Organization creation, relationship links, sources for material facts, and decisions about uncertain matches, conflicts, or sensitive material.
- The approved Contact has at least a full name, documented business relevance, and a citation. Include corroborated contact details, current job title and role, affiliations, related Contacts and how they are connected, and a short factual summary when available.
- Vex has saved and validated the approved records. Reading the Contact back confirms that its fields, notes, and links match the approval. Report the affected record IDs and items left unresolved.

The skill prepares research, matches, and suggested changes. The operator decides uncertain identities and affiliations, conflicting values, inclusion of flagged material, and approval to write.

## Edge cases

| Case | Expected handling |
| --- | --- |
| An existing Contact has a middle initial or a different email | Look for corroboration through an exact mobile match or the name and organization, supported by a professional profile or public search. Show the match evidence at review. |
| The same person appears only in notes or another CRM record | Reuse the reference as evidence and check for a Contact before proposing a new one. |
| Several people share a name or the sources disagree on their employer | Show the alternatives and supporting sources. Ask the operator to confirm the identity and affiliation. |
| The person is mentioned in a private source with sensitive details | Propose the permitted fields and a short cited summary. Apply the exclusions and sensitive-material decision above. |

The middle-initial and alternate-email cases come from operator experience. No specific record or file was supplied for rechecking them.

## Vex implementation notes

The current Contact contract provides email addresses, phone identifiers, organization links, and shared related-record and evidence links. Job title, role, and relationship context can go in the Contact's Markdown body in the first version. Link to existing related Contacts and explain each relationship in the body. Verify which private-source searches are available to the installed workflow before promising coverage. The proposed Organization creation depends on a separate skill that still needs to be defined.
