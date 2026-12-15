# How others read healthcare documents

Status: 15 Dec 2026. Compiled from a ChatGPT research summary the team shared, plus our own earlier research under `AIDocs/product`. The figures are what each company or its cloud vendor published in customer stories and marketing. **We have not checked them independently, and none was measured on DME faxes.** The links point to the public sources; open them before quoting a figure outside this folder.

## The pattern

Nobody we found solves document intake with one OCR engine. The common shape, usually called intelligent document processing (IDP), is a layered pipeline:

1. Intake from fax, PDF, scan, email or upload.
2. Page clean-up, splitting and classification.
3. OCR and layout from a managed service, with specialist or vision models only where a page needs them.
4. Reconciliation: compare readings, keep coordinates, score confidence, keep the evidence.
5. Business and clinical extraction, checked by rules.
6. Human review for what is uncertain.
7. Corrections feed evaluation and routing.

The important distinction: a company can own its *platform and workflow* without having trained its own OCR model. Almost all of them do exactly that.

## Healthcare organisations

| Who | What they use | What they built themselves | Published result | Source |
|---|---|---|---|---|
| **eClinicalWorks** | Azure AI services and Azure AI Document Intelligence | Fax classification and matching faxes to patient records, inside their EHR | Nearly 2.2 million faxes across 427 practices; patient matching 75–85%; up to a minute saved per fax | [Microsoft customer story, Dec 2024](https://www.microsoft.com/en/customers/story/20380-eclinicalworks-azure-ai-services) |
| **Redox** | Amazon Bedrock with Amazon Nova Lite | A generative-AI step inside its existing integration platform, classifying and routing faxes to 1,200+ destinations | 85–90% classification accuracy at launch; in production in four weeks | [AWS case study](https://aws.amazon.com/solutions/case-studies/redox-case-study/) |
| **Amazon Pharmacy** | Amazon Textract for faxed prescriptions; Comprehend Medical | Its own structuring of prescription data; generative AI for interpretation and support | Not given as one figure | [AWS case study](https://aws.amazon.com/solutions/case-studies/amazon-pharmacy-improves-customer-care-case-study/) |
| **Anthem** | Amazon Textract for text, handwriting and form data | Classification and indexing of claims documents | 80% of the claims-processing workflow automated | [AWS case study](https://aws.amazon.com/solutions/case-studies/anthem/) |
| **CDPHP** | Textract and Comprehend Medical | Its own ML models to normalise medical data | 60% efficiency gain for the use cases described | [AWS case study](https://aws.amazon.com/solutions/case-studies/cdphp-case-study/) |
| **UCSF Health** | Not disclosed | An internal pharmacy fax tool that reads, labels, renames and files faxes; staff report mismatches; duplicate-fax detection added later | Qualitative | [ASHP case study](https://www.ashp.org/pharmacy-practice/resource-centers/digital-health-and-artificial-intelligence/ai-case-studies/ucsf-health) |
| **Tennr** (DME and referral intake) | RaeLM: fine-tuned open-source models (the CEO named Mistral and Llama) behind an orchestrator that can swap models | Classification and reading in one vision-language model, trained on their documents | Training-set size is a newsletter's claim, not the company's | [our earlier research](../../product/industry/omnichannel-intake/how-the-automation-is-built.md) |

How to read the numbers:

- eClinicalWorks's 75–85% is **patient matching**, not field accuracy.
- Redox's 85–90% is **document classification**, not reading.
- None of them claims to read every difficult handwritten order without a person.

## Document-AI vendors

These companies sell document processing as their product. Their accuracy claims are marketing, not independent proof on poor faxes.

| Vendor | Approach | Deployment | Source |
|---|---|---|---|
| **Hyperscience** (Hypercell) | Its own document models plus the ORCA vision-language framework; specialist and generative models, automatic checks, targeted human review; built for handwriting | On-premises, private cloud, SaaS | [Hypercell](https://www.hyperscience.ai/platform/hypercell/) |
| **ABBYY Vantage** | Prebuilt and customer-trained "skills" for classification, extraction and validation; ongoing accuracy monitoring | ABBYY cloud, or customer-controlled on-premises or private Azure | [Vantage](https://www.abbyy.com/vantage/) |
| **UiPath IXP** | Different methods for structured, semi-structured and unstructured documents; field-level attribution, confidence, audit trail, human validation; first- and third-party models | UiPath platform | [IXP](https://www.uipath.com/product/ixp) |

## Where each approach fits

| Approach | Examples | Our view |
|---|---|---|
| Managed OCR plus our own workflow | eClinicalWorks, Anthem | Proven and practical. **Our base** |
| Managed OCR plus generative AI | Redox, Amazon Pharmacy | Strong and current. **Our second reader and field readers** |
| Own document-AI platform with own models | Hyperscience, ABBYY, Tennr | Right when document processing *is* the product and the training data exists. Revisit once our corrections build a labelled set |
| Focused internal tool | UCSF Health | Works for one narrow workflow |
| Our own OCR foundation model | None of the above | Not the right investment for us |

## What we take from this

1. **Buy the OCR, build the intelligence.** Azure DI for words and positions; our own triage, routing, evidence, review and learning ([design.md](./design.md)).
2. **Add generative AI as a step, not a replacement.** Redox added a model to the platform it had; so do we: the page sorter and the two field readers already sit behind ports.
3. **Keep the model swappable.** Tennr's orchestrator swaps models as better ones appear. Our `DocumentReader` and `LanguageModel` ports do the same, and `engine` on every page records which one read it.
4. **Duplicate faxes are a real problem.** UCSF added detection after go-live; we build it into triage from the start ([page-routing.md](./page-routing.md#a3-duplicate-pages)).
5. **Measure the right thing.** Published numbers mix matching, classification and automation rates. Ours are field accuracy and wrong values accepted, per field type ([benchmark.md](./benchmark.md)).
6. **Our edge is the healthcare layer, not the OCR.** A generic engine reads text. We must also know whether the patient matches, whether the diagnosis supports the equipment, whether the HCPCS code and NPI are valid, whether the order is signed and complete, and which fields need a person. Over time, our labelled faxes and reviewers' corrections are worth more than any engine.

## Same layer, other documents

The reading layer is shared. Each workflow brings its own fields, rules and review policy and reuses triage, routing, evidence and the benchmark:

| Workflow | Module | What it reads |
|---|---|---|
| DME fax intake (first, fully tuned) | `intake` | Patient, provider, insurance, diagnosis, equipment, order |
| EOB and ERA | `billing` (`eob_reader.py`) | Payer, claims, adjustments, payments, denials |
| Invoices | `payables` (`invoice_reader.py`) | Vendor, line items, totals |
| Prior authorisation | `intake` (authorisation replies) | Payer decision, dates, codes |
| Compliance and knowledge | `compliance`, `knowledge` | Signed forms, policy documents |
