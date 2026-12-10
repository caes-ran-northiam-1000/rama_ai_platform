#!/usr/bin/env python3
"""Corpus canon migration: schema cleanup, topic normalization, ID normalization,
dedup marking, validation, promotion for knowledge_source/default.

Usage: .venv/bin/python scripts/corpus_canon_migration.py [--dry-run] [--ts TS]
Writes staging + reports under knowledge_source/default/_staging|_reports/<ts>/.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "rama_data_room" / "knowledge_source" / "default"  # per-domain knowledge_source_*.jsonl layout
REQUIRED = ["record_id", "record_type", "question", "answer", "topic",
            "context", "language", "tags", "source_location"]
ALLOWED = set(REQUIRED) | {"legacy_id", "status", "removal_reason", "canonical_record_id"}
CANON = {
    "physics", "chemistry", "biology", "astronomy_space_science", "earth_sciences",
    "environmental_science", "genetics_biotechnology", "agricultural_science",
    "pure_mathematics", "applied_mathematics", "statistics_probability",
    "logic_reasoning", "discrete_mathematics", "computational_science",
    "computer_science", "software_engineering", "web_development",
    "mobile_desktop_development", "databases_data_engineering", "artificial_intelligence",
    "llm_generative_ai", "data_science_analytics", "systems_architecture",
    "cybersecurity", "networking_telecommunications", "cloud_computing", "devops_sre",
    "hardware_electronics", "it_support_administration",
    "mechanical_engineering", "electrical_engineering", "civil_structural_engineering",
    "chemical_engineering", "biomedical_engineering", "industrial_manufacturing",
    "robotics_automation",
    "anatomy_physiology", "clinical_medicine", "medical_specialties",
    "surgery_procedures", "pharmacology_medicines", "psychiatry",
    "public_health_epidemiology", "nursing_allied_health", "medical_research_diagnostics",
    "cognitive_psychology", "clinical_psychology", "developmental_psychology",
    "social_psychology", "personality_individual_differences", "behavioral_neuroscience",
    "human_development_wellbeing",
    "business_management", "entrepreneurship_startups", "business_strategy",
    "operations_supply_chain", "product_project_management", "human_resources",
    "marketing_branding", "sales_customer_success",
    "microeconomics", "macroeconomics", "international_economics", "personal_finance",
    "investment_finance", "banking_financial_systems", "accounting_auditing",
    "corporate_finance_risk",
    "constitutional_law", "civil_criminal_law", "commercial_corporate_law",
    "international_law", "intellectual_property", "technology_privacy_law",
    "public_administration_policy", "human_rights_justice",
    "world_history", "regional_national_history", "political_military_history",
    "history_of_science_technology", "physical_geography", "human_geography",
    "geopolitics_international_relations",
    "sociology", "anthropology", "political_science", "international_relations",
    "demography_migration", "communication_media", "linguistics_languages",
    "metaphysics_epistemology", "ethics_moral_philosophy", "logic_philosophy_of_science",
    "political_social_philosophy", "religious_studies", "mythology_folklore",
    "aesthetics_cultural_philosophy",
    "education_pedagogy", "academic_research_methods", "learning_study_skills",
    "career_professional_development", "technical_writing_documentation",
    "scholarship_academic_disciplines",
    "literature_writing", "visual_arts", "graphic_design_illustration", "music",
    "film_theatre_performing_arts", "architecture_interior_design",
    "gaming_interactive_media",
    "nutrition_dietetics", "fitness_sports_exercise", "sleep_lifestyle_health",
    "food_culinary_science", "home_living_household", "fashion_beauty_personal_care",
    "relationships_family_parenting", "travel_tourism_hospitality",
    "climate_change_sustainability", "energy_power_systems", "water_resources_sanitation",
    "urban_planning_transport", "disaster_risk_management", "development_studies",
    "general_knowledge", "practical_life_skills", "consumer_products_services",
    "government_civic_services", "reference_definitions", "miscellaneous_unclassified",
}
assert len(CANON) == 130, len(CANON)

# file stem -> (id prefix, default canon topic or None)
FILE_MAP = {
    "agriculture": ("agriculture", "agricultural_science"),
    "anthropology": ("anthropology", "anthropology"),
    "architecture": ("architecture", "architecture_interior_design"),
    "astronomy": ("astronomy", "astronomy_space_science"),
    "biochemistry": ("biochemistry", "biology"),
    "biology": ("biology", "biology"),
    "business": ("business", "business_management"),
    "chemistry": ("chemistry", "chemistry"),
    "climate_science": ("climate_science", "climate_change_sustainability"),
    "computer_science": ("computer_science", "computer_science"),
    "ecology": ("ecology", "environmental_science"),
    "economics": ("economics", "microeconomics"),
    "education": ("education", "education_pedagogy"),
    "engineering": ("engineering", "industrial_manufacturing"),
    "finance": ("finance", "investment_finance"),
    "genetics": ("genetics", "genetics_biotechnology"),
    "geography": ("geography", "physical_geography"),
    "geology": ("geology", "earth_sciences"),
    "history": ("history", "world_history"),
    "international_relations": ("international_relations", "international_relations"),
    "law": ("law", "civil_criminal_law"),
    "linguistics": ("linguistics", "linguistics_languages"),
    "logic": ("logic", "logic_reasoning"),
    "marketing": ("marketing", "marketing_branding"),
    "materials_science": ("materials_science", "industrial_manufacturing"),
    "mathematics": ("mathematics", "pure_mathematics"),
    "medicine": ("medicine", "clinical_medicine"),
    "meteorology": ("meteorology", "earth_sciences"),
    "microbiology": ("microbiology", "biology"),
    "neuroscience": ("neuroscience", "behavioral_neuroscience"),
    "nutrition": ("nutrition", "nutrition_dietetics"),
    "oceanography": ("oceanography", "earth_sciences"),
    "pharmacology": ("pharmacology", "pharmacology_medicines"),
    "philosophy": ("philosophy", "metaphysics_epistemology"),
    "physics": ("physics", "physics"),
    "political_science": ("political_science", "political_science"),
    "psychiatry": ("psychiatry", "psychiatry"),
    "psychology": ("psychology", "cognitive_psychology"),
    "public_health": ("public_health", "public_health_epidemiology"),
    "rama_ai": ("rama_ai", None),
    "sociology": ("sociology", "sociology"),
    "statistics": ("statistics", "statistics_probability"),
    "theology": ("theology", "religious_studies"),
    "urban_planning": ("urban_planning", "urban_planning_transport"),
}

# Ordered global keyword rules: (regex, canon). First match wins.
# Applied to "old_topic || question" lowercased. Specific before general.
RULES = [
    (r"pharmacolog|drug|medication|dosage|pharmacokinetic|adverse drug|aspirin|ibuprofen|acetaminophen|placebo-controlled", "pharmacology_medicines"),
    (r"vaccin|epidemiolog|pandemic|epidemic|disease outbreak|public health|sanitation|life expectancy|non-communicable|contact tracing|quarantine", "public_health_epidemiology"),
    (r"surg|anesthe", "surgery_procedures"),
    (r"schizophren|bipolar|antipsychotic|electroconvulsive|psychopharmacolog|psychiatric disorder", "psychiatry"),
    (r"digestive system|muscle|sensation|human senses|endocrine|nervous system|homeostasis|circadian|organ system|physiology|anatom", "anatomy_physiology"),
    (r"diagnos|biomarker|clinical trial|medical research", "medical_research_diagnostics"),
    (r"gene therapy|genomic|genome-wide|polygenic|genetic counseling|carrier screening|mitochondrial dna|transposable element|heritability|mendelian|genetic linkage|recombination|genomic imprinting|mutation", "genetics_biotechnology"),
    (r"machine learning|neural network|deep learning|large language model|\bllm\b|transformer|generative ai|chatbot|turing test|supervised learning|unsupervised learning", "artificial_intelligence"),
    (r"cybersecurity|cryptograph|malware|phishing|data breach|encryption", "cybersecurity"),
    (r"database|sql query|data pipeline|data warehouse", "databases_data_engineering"),
    (r"web development|frontend|backend|website", "web_development"),
    (r"compiler|programming language|software engineering|debugging|version control", "software_engineering"),
    (r"cloud computing|\baws\b|\bazure\b|\bgcp\b", "cloud_computing"),
    (r"kubernetes|ci/cd|container orchestration|containerization|devops|\bsre\b|site reliability", "devops_sre"),
    (r"robot|automation system", "robotics_automation"),
    (r"supply and demand|price elasticity|market equilibrium|game theory|auction theory|mechanism design|prisoner|externality|public good|oligopoly|monopoly|perfect competition", "microeconomics"),
    (r"inflation|gdp\b|gross domestic|recession|unemployment|monetary policy|fiscal policy|central bank|interest rate|business cycle|aggregate demand", "macroeconomics"),
    (r"international trade|tariff|exchange rate|balance of payments|wto\b|trade agreement", "international_economics"),
    (r"stock market|bond|portfolio|derivative|option pricing|hedg|discounted cash flow|time value of money|capital asset pricing|efficient market|valuation|securitiz", "investment_finance"),
    (r"bank capital|fractional reserve|financial crisis|systemic risk|bank run|capital requirement", "banking_financial_systems"),
    (r"accrual accounting|financial statement|balance sheet|income statement|audit|accounting", "accounting_auditing"),
    (r"corporate finance|capital structure|dividend|merger|acquisition|leverage", "corporate_finance_risk"),
    (r"personal finance|credit score|mortgage|retirement saving|budgeting", "personal_finance"),
    (r"judicial review|separation of powers|constitutional amendment|constitutional court|originalism|living constitutionalism", "constitutional_law"),
    (r"intellectual property law|patent law|copyright law|trademark law|patent (system|office|application|prosecution)|copyright (protection|infringement|law)|trademark (registration|infringement|law)|ip law|ip rights|industrial design right|trade secret", "intellectual_property"),
    (r"international law|extradition|treaty|jurisdiction", "international_law"),
    (r"human rights|refugee (rights|law|status|protection)|asylum (law|right|seeker)|transitional justice|humanitarian intervention|responsibility to protect|genocide (convention|law|prevention)|war crime|crimes against humanity|international criminal|humanitarian law|geneva convention|refugee convention|human rights violation", "human_rights_justice"),
    (r"contract law|tort|negligence|liability|common law|civil law|stare decisis|precedent|criminal law|criminal liability", "civil_criminal_law"),
    (r"human geography|cultural geography|political geography|economic geography|geography of (migration|inequality|tourism|development|cities|population|language|religion|health|education|crime|gender|culture|politics|economy|poverty|wealth|urbanization|globalization)", "human_geography"),
    (r"demography|demographic|population growth|fertility rate|mortality rate|population pyramid|population aging|population decline|population density|population distribution|population structure|population composition|migration|immigration|emigration|refugee|diaspora|exodus|mass migration|forced migration|voluntary migration|internal migration|international migration|rural-urban migration|urban-rural migration|push factor|pull factor", "demography_migration"),
    (r"plate tectonic|earthquake|volcano|igneous|sedimentary|metamorphic|mineral|rock cycle|fossil|stratigraphy|ice age|paleoclimat|geolog", "earth_sciences"),
    (r"ocean current|gulf stream|sea level|tsunami|tide|wave height|marine sediment|ocean acidification|dead zone|plankton", "earth_sciences"),
    (r"star cluster|galaxy|exoplanet|black hole|neutron star|supernova|cosmolog|big bang|dark matter|dark energy|solar system|nebula|asteroid|comet|universe|space weather|solar flare|coronal mass|pulsar|quasar|light-year|parsec", "astronomy_space_science"),
    (r"newton'?s|thermodynamic|entropy|quantum|relativity|wave-particle|electromagnet|coulomb|faraday|lorentz|schr[oö]dinger|photoelectric|time dilation|length contraction|kinematic|friction|momentum|projectile|orbital mechanics|heat engine|rocket equation|thin lens|spherical mirror|twin paradox|equipartition|capacitor|inductor|semiconductor physics", "physics"),
    (r"metabolism|enzyme|atp\b|cell membrane|protein folding|photosynthesis|cellular respiration|dna replication|rna\b|ribosome|chromosome|organelle|mitochondri|chloroplast|osmosis|diffusion|homeostasis", "biology"),
    (r"evolution|natural selection|speciation|adaptation|coevolution|symbiosis|pollination|migration of species", "biology"),
    (r"ecological|ecosystem|food web|keystone species|biodiversity|extinction|population biology|succession|habitat|biome|ecology|environmental", "environmental_science"),
    (r"bacteria|virus|fung|microbe|pathogen|antibiotic|germ theory|prion|parasite|protozoa|extremophile|phage", "biology"),
    (r"crop|farm|soil health|irrigation|livestock|agricultur|plant breeding|aquaculture|agro|precision agriculture|farming|harvest|pesticide|fertiliz", "agricultural_science"),
    (r"climate change|global warming|greenhouse gas|carbon budget|carbon emission|climate model|climate sensitivity|ipcc|carbon dioxide removal|geoengineering|climate feedback|extreme weather attribution", "climate_change_sustainability"),
    (r"scientific method|research method|peer review|literature review|thesis|dissertation|empirical research|study design|null hypothesis|control group|experimental group|randomized controlled|informed consent|institutional review|conflict of interest|funding source|academic integrity|plagiarism|academic misconduct|academic fraud|academic cheating", "academic_research_methods"),
    (r"study method|study skill|study technique|study habit|study strategy|study tip|study guide|study plan|study schedule|study routine|study session|study break|study environment|study space|study desk|study timer|mnemonic|spaced repetition|active recall|elaborative interrogation|interleaving|dual coding|concrete examples|self-explanation|retrieval practice|practice testing|distributed practice|spacing effect|testing effect|generation effect|production effect|enactment effect|subject-performed task", "learning_study_skills"),
    (r"diet|nutrition|nutrient|vitamin|calorie|mineral deficiency|malnutrition|obesity|macronutrient|glycemic|mediterranean diet|ultra-processed|hydration|electrolyte|food label|eating habit", "nutrition_dietetics"),
    (r"physical exercise|exercise physiology|exercise science|exercise program|exercise routine|workout|strength training|weight training|cardio training|endurance training|physical fitness|athletic training|sports medicine|sports science|fitness tracker|personal trainer|sports nutrition|sports injury|sports performance|athletic performance|physical conditioning|military training|crossfit|\bhiit\b|\byoga\b|martial arts|olympic|paralympic|super bowl|world cup|nba finals|nhl finals|mlb world series|march madness", "fitness_sports_exercise"),
    (r"insomnia|sleep disorder|sleep hygiene|sleep-wake|sleep apnea|sleep deprivation|sleep quality|lucid dream|nightmare|dream interpretation|dream analysis|circadian rhythm|rem sleep|sleep stage|sleep cycle|sleep and (memory|learning|health|cognition)|why we dream|purpose of dreaming|sleep science|sleep research|sleep medicine|polysomnography|actigraphy", "sleep_lifestyle_health"),
    (r"cooking|culinary|recipe|baking|food preparation|fermentation", "food_culinary_science"),
    (r"home maintenance|home improvement|household maintenance|household management|home repair|home renovation|home decor|interior design|home staging|real estate|mortgage|renting|leasing|tenant|landlord|property management|home insurance|home security|smart home|home office|home organization|decluttering|minimalism|tiny house|homesteading|prepper|gardening|landscaping|lawn care|pest control|home inspection|home appraisal|home valuation|home equity|home loan|home refinancing|foreclosure|home flip|fix and flip|real estate investing|realtor", "home_living_household"),
    (r"fashion|cosmetic|skincare|makeup|grooming|beauty (industry|product|treatment|pageant|standard)|personal care|salon|barber|hairstyle|manicure|pedicure|tattoo|piercing|plastic surgery|cosmetic surgery|dermatology|esthetician|cosmetologist|microblading|keratin treatment|hair transplant|alopecia|acne|eczema|psoriasis|rosacea|wrinkle|anti-aging|collagen|retinol|sunscreen|moisturizer|exfoliant|microneedling|laser hair removal|waxing|threading|sugaring|beard|moustache|mustache|sideburn|eyebrow|eyelash|brow|nail art|nail polish", "fashion_beauty_personal_care"),
    (r"marriage counseling|divorce|couples therapy|romantic relationship|dating advice|family therapy|blended family|empty nest|long-distance relationship|open relationship|polyamory|monogamy|celibacy|single parent|domestic partner|civil union|same-sex marriage|arranged marriage|common-law spouse", "relationships_family_parenting"),
    (r"travel and tourism|tourism industry|tourist destination|international tourism|mass tourism|tourism economics|tourism development|tourism policy|tourism management|tourism marketing|tourism promotion|vacation|sightseeing|hotel industry|airline industry|cruise industry|tour operator|travel agency|tour guide|tour package|package tour|guided tour|walking tour|bus tour|boat tour|train tour|plane tour|helicopter tour|bike tour|hiking tour|trekking tour|safari|ecotourism|sustainable tourism|responsible tourism|ethical tourism|volunteer tourism|medical tourism|dental tourism|religious tourism|pilgrimage|holy land|sacred site|religious site|religious destination|spiritual retreat|meditation retreat|yoga retreat|wellness retreat|spa retreat|detox retreat|health retreat|fitness retreat|weight loss retreat|luxury retreat|budget retreat|hostel|motel|inn|lodge|resort|hotel|guesthouse|bed and breakfast|vacation rental|airbnb|cabin|cottage|villa|apartment|condo|timeshare|vacation club|travel club|loyalty program|frequent flyer|airline miles|hotel points|reward program", "travel_tourism_hospitality"),
    (r"solar panel|wind turbine|power plant|electricity grid|nuclear power|battery storage|renewable energy|energy efficiency|power generation", "energy_power_systems"),
    (r"wastewater|drinking water|water treatment|water supply|sanitation|desalination|water scarcity|water pollution", "water_resources_sanitation"),
    (r"zoning|transit-oriented|urban sprawl|gentrification|smart city|walkability|urban renewal|informal settlement|city planning|urban design|public space|housing policy", "urban_planning_transport"),
    (r"disaster risk|disaster preparedness|disaster mitigation|disaster response|emergency preparedness|fema|hurricane preparedness|earthquake preparedness|flood preparedness|tsunami warning|wildfire preparedness|emergency evacuation|disaster recovery|business continuity|crisis management|emergency management (plan|system|procedure|team|coordinator|official|authorit|agency)", "disaster_risk_management"),
    (r"development economics|developing countr|third world|foreign aid|sustainable development|development studies|development policy|economic development|human development|absolute poverty|poverty reduction|poverty alleviation|poverty trap|poverty line|multidimensional poverty", "development_studies"),
    (r"bud dha|buddhism|brahman|vedanta|ved[āa]nta|hindu|jain|jainism|islam|muslim|quran|koran|christian|bible|jewish|torah|sikh|sikhism|taoism|taoist|confucian|confucianism|atheis|agnostic|theolog|soul|afterlife|karma|nirvana|reincarnation|salvation|original sin|prayer|meditation retreat|monastic|sacred|divine|god exists|existence of god|problem of evil|religious experience|secular", "religious_studies"),
    (r"myth|legend|folklore|fairy tale|epic poem|creation myth|trickster|folktale", "mythology_folklore"),
    (r"utilitarian|deontolog|virtue ethics|kantian|consequentialism|moral philosophy|ethics|moral dilemma|moral responsibility|altruism|egoism", "ethics_moral_philosophy"),
    (r"frege|kripke|rigid designator|descriptivist|sense and reference|philosophy of language|philosophy of mind|philosophy of consciousness", "metaphysics_epistemology"),
    (r"skeptic|justified belief|theory of knowledge|epistemolog|cartesian|descartes|plato|knowledge claim|justification|truth|belief|innate idea|empiricism|rationalism|phenomen|existential|nihilism|ontology|metaphysic|personal identity|free will|determinism|causation|necessary|contingent|essence|universals|particulars|abstract object|number exists|mathematical object", "metaphysics_epistemology"),
    (r"philosophy of science|scientific realism|underdetermination|paradigm|falsifiability|demarcation", "logic_philosophy_of_science"),
    (r"political philosophy|social contract|rawls|distributive justice|libertarian|marx|class struggle|alienation|political obligation|civil disobedience|utopia|dystopia", "political_social_philosophy"),
    (r"aesthetic|beauty|artwork|literature|novel|poetry|poem|fiction|drama|cinema|film theory|interpretation of art|sublime", "aesthetics_cultural_philosophy"),
    (r"ethnograph|kinship|ritual|cultural relativism|gift exchange|descent group|fieldwork|participant observation|tribe|clan|totem|taboo|rite of passage", "anthropology"),
    (r"sociolog|social stratification|social inequality|social class|deviance|socialization|social institution|urbanization|social movement|social construct|culture of|subculture|counterculture|social norm|collective behavior|crowd|mob|social network|social capital|social mobility", "sociology"),
    (r"democracy|election|parliament|federalism|political party|public policy|bureaucracy|voting|legislature|separation of powers government|political system|regime|authoritarian|populism|political ideology|campaign|referendum|plebiscite", "political_science"),
    (r"civil war|military history|battle of|war of|treaty of|peace settlement|genocide|war crime|revolutionary war|world war|cold war|arms race|nuclear deterrence", "political_military_history"),
    (r"scientific revolution|industrial revolution|history of technology|invention of|history of science", "history_of_science_technology"),
    (r"ancient|medieval|renaissance|enlightenment|colonial|imperial|decolonization|modern era|bronze age|iron age|middle ages|dark ages|world war|cold war|ancient egypt|roman empire|greek|byzantine|ottoman|mughal|tang dynasty|song dynasty|ming dynasty|qing dynasty|aztec|maya|inca|mesopotamia|persia|carthage|viking|crusade|reformation|napoleon|world war i|world war ii|great depression|civil rights movement|feminist movement|abolition|suffrage", "world_history"),
    (r"grammar|syntax|semantics|phonolog|phonetic|morpholog|pragmatic|bilingual|dialect|pidgin|creole|language family|language acquisition|sign language|writing system|etymolog|lexicograph|discourse analysis|sociolinguistic|historical linguistics|computational linguistics|semantics of", "linguistics_languages"),
    (r"algorithm complexity|big o|data structure|turing machine|computability|formal language|automata|recursion|hash|sorting algorithm|graph algorithm|np-complete|dynamic programming|greedy algorithm|divide and conquer|backtracking|dynamic programming", "computer_science"),
    (r"memory hierarchy|operating system|process scheduling|virtual memory|cache|cpu|processor|instruction set|assembly language|binary|hexadecimal|boolean logic|logic gate|transistor|computer architecture|von neumann", "computer_science"),
    (r"tautology|syllogism|validity|soundness|logical fallacy|modus ponens|modus tollens|propositional logic|predicate logic|first-order logic|set theory|gödel|goedel|incompleteness|russell'?s paradox|liar paradox|proof by|mathematical induction|logical consequence|entailment|argument|premise|conclusion", "logic_reasoning"),
    (r"matrix|vector|eigenvalue|calculus|derivative|integral|differential equation|algebra|polynomial|trigonometry|logarithm|exponent|sequence|series|limit|continuity|topology|group theory|ring theory|number theory|combinatorics|probability theory|statistics|regression|hypothesis test|p-value|confidence interval|bayesian|sampling|variance|standard deviation|correlation|causation|experimental design|randomized|survey method|simpson'?s paradox|time series", "statistics_probability"),
    (r"theorem|proof|axiom|conjecture|lemma|corollary|mathematical object|infinity|infinitesimal|continuum hypothesis|cardinality|set theory|category theory|galois|topology|manifold|differential geometry|number theory|abstract algebra|discrete math|graph theory|combinatorics|mathematical logic|formal proof|constructive math|intuitionism", "pure_mathematics"),
    (r"optimization|numerical method|approximation|modeling|simulation|applied mathematics|operations research|linear programming|game theory mathematical|statistics applied|differential equation model|mathematical model", "applied_mathematics"),
    (r"bridge|skyscraper|structural engineering|civil engineering|load-bearing|beam|truss|foundation|tunnel|dam|road|highway|traffic engineering|water treatment|wastewater treatment|irrigation engineering", "civil_structural_engineering"),
    (r"motor|generator|power grid|circuit|semiconductor fabrication|chip|transistor fabrication|signal processing|fourier|electrical engineering|electronics|antenna|battery|transformer|power electronics|control system|feedback loop|thermostat|automation control", "electrical_engineering"),
    (r"heat engine|thermodynamics engineering|fluid mechanics|turbulence|pipe flow|rocket|aircraft|aviation|aerospace|mechanical engineering|manufacturing process|machining|welding|thermodynamic cycle|hvac|refrigeration|pump|turbine|gear|bearing|stress analysis|fatigue|vibration", "mechanical_engineering"),
    (r"chemical engineering|reactor design|distillation column|absorption column|process engineering|petrochemical|industrial chemical process", "chemical_engineering"),
    (r"biomedical engineering|prosthetic|medical device|implan|bionic|medical imaging engineering|tissue engineering", "biomedical_engineering"),
    (r"supply chain|operations management|lean|toyota production|logistics|inventory|quality control|six sigma|production planning|manufacturing|industrial engineering|process improvement|kaizen", "industrial_manufacturing"),
    (r"materials science|crystal defect|dislocation|phase diagram|alloy|polymer|ceramic|composite material|carbon fiber|corrosion|coating|biomaterial|heat treatment|superconductivity|perovskite|additive manufacturing|3d printing|metamaterial|semiconductor material|thin film|nanomaterial|graphene|carbon nanotube|smart material|piezoelectric|shape memory alloy", "industrial_manufacturing"),
    (r"cognitive|memory|attention|perception|decision-making|judgment|bias|heuristic|reasoning|problem solving|language processing|bilingual brain|neuropsycholog|cognitive science", "cognitive_psychology"),
    (r"therapy|therapeutic|depression|anxiety|ptsd|trauma|ocd|phobia|eating disorder|substance abuse|addiction treatment|counseling|psychotherapy|cbt|cognitive behavioral|mindfulness therapy|group therapy|family therapy|clinical psychology|diagnosis of mental|mental disorder|mental illness", "clinical_psychology"),
    (r"child development|piaget|vygotsky|attachment theory|developmental milestone|adolescent development|developmental psychology|aging|gerontology|lifespan development|parent-child|parenting|child rearing|raising children", "developmental_psychology"),
    (r"social psychology|conformity|obedience|bystander|deindividuation|social influence|persuasion|attitude|stereotype|prejudice|discrimination|group dynamics|intergroup|social identity|emotional labor|impression management|prosocial|altruism psychology|aggression|violence|bullying|crowd psychology|mob behavior|social facilitation|social loafing", "social_psychology"),
    (r"personality|big five|trait theory|individual differences|temperament|character|myers-briggs|enneagram|self-esteem|self-concept|motivation|emotion regulation|emotional intelligence|stress coping|resilience|well-being|happiness|life satisfaction|meaning in life|mindfulness|gratitude|positive psychology|flow state|self-actualization|maslow", "personality_individual_differences"),
    (r"neurotransmitter|dopamine|serotonin|glutamate|gaba|acetylcholine|synapse|neuron|brain|cortex|hippocampus|amygdala|prefrontal|neural|neuroscience|cognitive neuroscience|consciousness|sleep brain|memory consolidation|long-term potentiation|neuroplasticity|mirror neuron|default mode|brain imaging|fmri|eeg|connectome|neural network brain", "behavioral_neuroscience"),
    (r"glial|glymphatic|myelin|blood-brain barrier|astrocyte|oligodendrocyte|microglia|node of ranvier|saltatory|neuroanatomy|brain structure|cerebellum|basal ganglia|thalamus|hypothalamus|pituitary|pineal|spinal cord|peripheral nervous|autonomic nervous|sympathetic|parasympathetic|cranial nerve|spinal nerve", "biology"),
    (r"entrepreneurship|startup|venture capital|business plan|pitch deck|founder|new venture|small business|franchise|business incubator|accelerator|lean startup|minimum viable product|product-market fit", "entrepreneurship_startups"),
    (r"business strategy|competitive advantage|strategic management|competitive strategy|porters five|swot|strategic planning|business model|value chain|core competency|differentiation strategy|cost leadership|blue ocean|disruptive innovation strategy", "business_strategy"),
    (r"operations|supply chain|logistics|inventory management|procurement|production planning|quality management|lean manufacturing|six sigma|operations research|scheduling|warehouse|distribution|fulfillment|demand planning|capacity planning", "operations_supply_chain"),
    (r"project management|product management|agile|scrum|kanban|product roadmap|product lifecycle|project planning|stakeholder management|risk management project|requirements gathering|product development|minimum viable product|product strategy|feature prioritization", "product_project_management"),
    (r"business management|general management|leadership|management theory|management science|organizational behavior|organizational culture|organizational structure|team management|corporate governance|business ethics|span of control|unity of command|scalar chain|line and staff|functional organization|divisional organization|matrix organization", "business_management"),
    (r"career development|career path|career ladder|career mobility|career change|career transition|resume|interview preparation|interview skills|job search|job hunting|cover letter|linkedin profile|professional development|mentorship|apprenticeship|internship|co-op|externship|fellowship|residency|traineeship|vocational training|technical training|on-the-job training", "career_professional_development"),
    (r"human resources|hr management|recruitment|hiring|onboarding|employee training|performance appraisal|compensation|employee benefits|employee relations|workforce planning|talent management|employee engagement|job satisfaction|labor relations|collective bargaining|strike action|wage bargaining|wage determination|wage theory|wage labor|piece-rate|salary|employee handbook|hr policy|human capital|diversity and inclusion|layoff|downsizing|severance|turnover|attrition|retention", "human_resources"),
    (r"marketing|branding|advertis|promotion|publicity|sales|customer|market research|market segmentation|target market|marketing mix|four p|consumer behavior|consumer psychology|customer lifetime value|word-of-mouth|influencer marketing|product positioning|brand|logo|slogan|commercial|advertising|marketing campaign|digital marketing|content marketing|email marketing|\bseo\b|\bsem\b|\bppc\b|viral marketing|sponsorship|product placement|customer journey|customer experience|customer satisfaction|customer loyalty|customer retention|customer acquisition|net promoter", "marketing_branding"),
    (r"sales funnel|sales pipeline|sales quota|lead generation|account executive|account manager|customer success manager|sales process|sales strategy|cold call|upsel|cross-sell", "sales_customer_success"),
]
RULES = [(re.compile(p, re.I), t) for p, t in RULES]
assert all(t in CANON for _, t in RULES)

STOP_TAIL = set("""of in the a an to and or for with on at by from as is are was were be been being it its this that these those into about between through during under over after before than then so such not no do does did can could should would will shall may might must how what why when where which who whom whose if because while until against within without across per via vs etc i.e e.g terms term kind type sort make makes made take takes get gets go goes come comes give gives given use uses using used work works working call calls called based relate relates related according due due-to part parts""".split())

def norm_q(q: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (q or "").lower()).split())

def word_count(t: str) -> int:
    return len(re.findall(r"\S+", t or ""))

def classify(old_topic: str, question: str, tags: list, stem: str) -> str:
    text = f"{old_topic} || {question}"
    for rx, canon in RULES:
        if rx.search(text):
            return canon
    default = FILE_MAP.get(stem, (None, None))[1]
    return default or "miscellaneous_unclassified"

def is_truncated(topic: str, question: str) -> bool:
    t = topic.strip()
    if not t:
        return False
    if len(t) > 90:
        return True
    last = t.lower().rstrip(" .:;,").split()[-1] if t.split() else ""
    if last in STOP_TAIL or t.lower().rstrip().endswith(" in terms"):
        return True
    # topic is a strict word-prefix of the question -> likely truncated label
    nt, nq = norm_q(t), norm_q(question)
    if len(nt) >= 25 and nq.startswith(nt) and len(nq.split()) > len(nt.split()) + 2:
        return True
    return False

def subject_label(r: dict) -> str:
    """Tag-worthy subject label: reuse clean topic, else reconstruct from question."""
    topic = str(r.get("topic") or "").strip()
    q = str(r.get("question") or "").strip()
    if topic and not is_truncated(topic, q):
        label = re.sub(r"\s+", " ", topic).strip(" .:;,")
        return label[:90].rsplit(" ", 1)[0] if len(label) > 90 else label
    # reconstruct from question: first clause, strip scaffolding
    cand = re.split(r"[,;:\n?]|\s[-–—]\s", q)[0].strip()
    cand = re.sub(
        r"^(what|how|why|when|where|which|who|whom|whose|is|are|was|were|do|does|did|"
        r"can|could|should|would|will|explain|describe|discuss|give|state|compare|define|"
        r"list|tell|in detail|briefly|please)[\s,]*"
        r"(is|are|was|were|do|does|did|the|a|an|about|of|to)?[\s,]*", "", cand, flags=re.I)
    cand = re.sub(r"^(the|a|an)\s+", "", cand.strip(), flags=re.I)
    words = cand.split()
    while words and words[-1].lower().strip(".,;:") in STOP_TAIL:
        words.pop()
    if len(words) > 14:
        words = words[:14]
        while words and words[-1].lower() in STOP_TAIL:
            words.pop()
    label = " ".join(words).strip(" .:;,")
    if len(label) < 3 or not label:
        label = topic[:90] if topic else "unclassified-subject"
        if is_truncated(label, q):
            label = "unclassified-subject"
    if len(label) > 90:
        label = label[:90].rsplit(" ", 1)[0]
    words = label.split()
    while words and words[-1].lower().strip(".,;:") in STOP_TAIL:
        words.pop()
    label = " ".join(words).strip(" .:;,") or "unclassified-subject"
    low = label.lower()
    if len(words) == 1 and (len(low) < 4 or low in {
            "typically", "usually", "often", "generally", "mainly", "mostly",
            "presence", "absence", "unit", "units", "thing", "things", "stuff",
            "way", "ways", "kind", "sort", "part", "parts"}):
        label = "unclassified-subject"
    return label

def transform(r: dict, new_id: str, stem: str) -> dict:
    old_id = str(r.get("record_id") or "")
    old_topic = str(r.get("topic") or "")
    canon = classify(old_topic, str(r.get("question") or ""), r.get("tags") or [], stem)
    label = subject_label(r)
    tags = []
    seen = set()
    for t in list(r.get("tags") or []) + [label]:
        t = str(t).strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            tags.append(t)
    if not tags:
        tags = ["unclassified-subject"]
    rec = {
        "record_id": new_id,
        "record_type": "knowledge.qa",
        "question": str(r.get("question") or "").strip(),
        "answer": str(r.get("answer") or "").strip(),
        "topic": canon,
        "context": str(r.get("context") or "").strip(),
        "language": "en",
        "tags": tags,
        "source_location": str(r.get("source_location") or "").strip(),
    }
    if old_id and old_id != new_id:
        rec["legacy_id"] = old_id if not r.get("legacy_id") else str(r["legacy_id"])
        if r.get("legacy_id"):
            rec["legacy_id"] = str(r["legacy_id"]) if old_id == rec["legacy_id"] else old_id
    return rec

def detect_duplicates(recs: list[dict]) -> dict[int, tuple[int, str]]:
    """Return map index->(canonical_index, reason) for inferior duplicates."""
    n = len(recs)
    nq = [norm_q(str(r.get("question") or "")) for r in recs]
    # candidate pairs via shared content words
    index: dict[str, list[int]] = defaultdict(list)
    for i, q in enumerate(nq):
        words = {w for w in q.split() if len(w) >= 5}
        for w in words:
            index[w].append(i)
    pairs = set()
    for ids in index.values():
        if len(ids) > 400:
            continue
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                i, j = ids[a], ids[b]
                if i > j:
                    i, j = j, i
                pairs.add((i, j))
    # union-find
    parent = list(range(n))
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    confirmed = []
    for i, j in pairs:
        qi, qj = nq[i], nq[j]
        if not qi or not qj:
            continue
        wi = {w for w in qi.split() if len(w) >= 4}
        wj = {w for w in qj.split() if len(w) >= 4}
        if not wi or not wj:
            continue
        jac = len(wi & wj) / max(1, len(wi | wj))
        if jac < 0.45:
            continue
        ratio = difflib.SequenceMatcher(None, qi, qj).ratio()
        exact = qi == qj
        if exact or (ratio >= 0.90 and jac >= 0.55):
            # require some answer similarity for non-exact
            if not exact:
                ai = norm_q(str(recs[i].get("answer") or ""))[:400]
                aj = norm_q(str(recs[j].get("answer") or ""))[:400]
                if difflib.SequenceMatcher(None, ai, aj).ratio() < 0.55:
                    continue
            union(i, j)
            confirmed.append((i, j, "exact" if exact else "near"))
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    losers = {}
    dup_report = []
    for members in groups.values():
        if len(members) < 2:
            continue
        # best = longest answer, tie -> earliest index
        best = max(members, key=lambda i: (word_count(str(recs[i].get("answer") or "")), -i))
        for i in members:
            if i != best:
                losers[i] = best
        dup_report.append({"size": len(members), "members": members, "kept": best,
                           "questions": nq[best][:90]})
    return losers, dup_report, confirmed

def validate(records_by_file: dict[str, list[dict]]) -> list[str]:
    errs = []
    for fn, recs in records_by_file.items():
        ids = [r["record_id"] for r in recs]
        if len(ids) != len(set(ids)):
            errs.append(f"{fn}: duplicate record_id within file")
        prefix = FILE_MAP.get(fn[:-6], (None, None))[0]
        for idx, r in enumerate(recs):
            rid = r.get("record_id", "")
            if prefix and not re.fullmatch(rf"{re.escape(prefix)}_\d+", rid):
                errs.append(f"{fn}:{idx} bad id {rid}")
            keys = set(r)
            extra = keys - ALLOWED
            missing = [f for f in REQUIRED if f not in r]
            if extra:
                errs.append(f"{fn}:{rid} extra fields {sorted(extra)}")
            if missing:
                errs.append(f"{fn}:{rid} missing {missing}")
            if r.get("record_type") != "knowledge.qa":
                errs.append(f"{fn}:{rid} bad record_type")
            if r.get("language") != "en":
                errs.append(f"{fn}:{rid} bad language")
            for f in ("question", "answer", "topic", "context", "source_location"):
                if not str(r.get(f) or "").strip():
                    errs.append(f"{fn}:{rid} empty {f}")
            if word_count(str(r.get("answer") or "")) < 200:
                errs.append(f"{fn}:{rid} answer <200w")
            if not isinstance(r.get("tags"), list) or not r["tags"]:
                errs.append(f"{fn}:{rid} bad tags")
            if r.get("topic") not in CANON:
                errs.append(f"{fn}:{rid} bad topic {r.get('topic')}")
            if r.get("status") == "removed":
                for f in ("removal_reason", "canonical_record_id"):
                    if not r.get(f):
                        errs.append(f"{fn}:{rid} removed missing {f}")
            if "messages" in r or "article" in r:
                errs.append(f"{fn}:{rid} forbidden field present")
    return errs

def main() -> int:
    dry = "--dry-run" in sys.argv
    ts = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--ts=")), None)
    if not ts:
        import datetime
        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    staging = SRC / "_staging" / ts
    reports = SRC / "_reports" / ts
    staging.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)

    files = sorted(p for p in SRC.glob("*.jsonl") if p.is_file())
    all_recs = []   # (fn, rec)
    quarantine = []
    changed_ids = 0
    topics_reassigned = Counter()
    labels_added = Counter()
    for p in files:
        stem = p.stem.replace("knowledge_source_", "")
        prefix, _ = FILE_MAP.get(stem, (stem, None))
        seq = 0
        out_recs = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            seq += 1
            new_id = f"{prefix}_{seq:04d}"
            old_id = str(r.get("record_id") or "")
            if old_id != new_id:
                changed_ids += 1
            # quarantine check on transformed record
            t = transform(r, new_id, stem)
            # pre-transform quarantine: unrecoverable empties
            if (not t["question"] or not t["answer"] or word_count(t["answer"]) < 200
                    or not t["context"] or not t["source_location"]):
                quarantine.append({"file": p.name, "old_record_id": old_id,
                                   "problems": [k for k, v in
                                                {"question": t["question"], "answer": t["answer"],
                                                 "context": t["context"], "source_location": t["source_location"]}.items()
                                                if not str(v).strip()] +
                                               (["answer<200w"] if word_count(t["answer"]) < 200 else [])})
                continue
            out_recs.append(t)
            topics_reassigned[t["topic"]] += 1
            labels_added[t["tags"][-1]] += 1
        all_recs.extend((p.name, r) for r in out_recs)
        (staging / p.name).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out_recs),
            encoding="utf-8")

    flat = [r for _, r in all_recs]
    losers, dup_groups, confirmed = detect_duplicates(flat)
    n_removed = 0
    for idx, (fn, r) in enumerate(all_recs):
        if idx in losers:
            best_idx = losers[idx]
            best = all_recs[best_idx][1]
            r["status"] = "removed"
            r["removal_reason"] = "duplicate"
            r["canonical_record_id"] = best["record_id"]
            n_removed += 1
    # rewrite staging files with removal marks (need per-file regroup)
    by_file = defaultdict(list)
    for fn, r in all_recs:
        by_file[fn].append(r)
    for fn, recs in by_file.items():
        (staging / fn).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs),
            encoding="utf-8")

    # validation
    val_errors = validate(dict(by_file))
    active = sum(1 for r in flat if r.get("status") != "removed")
    removed = sum(1 for r in flat if r.get("status") == "removed")

    # coverage: stub domains (<50 active)
    stub = {fn[:-6]: sum(1 for r in recs if r.get("status") != "removed")
            for fn, recs in by_file.items()
            if sum(1 for r in recs if r.get("status") != "removed") < 50}

    change_log = {
        "run_timestamp": ts,
        "dry_run": dry,
        "files_modified": sorted(by_file),
        "records_examined": sum(len(v) for v in by_file.values()) + len(quarantine),
        "records_changed": changed_ids,
        "ids_changed": changed_ids,
        "legacy_ids_assigned": changed_ids,
        "topics_reassigned": dict(topics_reassigned),
        "tags_added": len(labels_added),
        "top_subject_labels": labels_added.most_common(40),
        "duplicates_detected": len(dup_groups),
        "duplicates_confirmed_pairs": len(confirmed),
        "duplicates_retained": len(dup_groups),
        "duplicates_marked_removed": n_removed,
        "duplicate_groups": dup_groups,
        "schema_fields_removed": ["messages", "article"],
        "quarantined": quarantine,
        "validation_errors": val_errors[:200],
        "validation_error_count": len(val_errors),
        "records_active": active,
        "records_removed": removed,
        "stub_domains": stub,
    }
    (reports / "change_log.json").write_text(json.dumps(change_log, indent=2, ensure_ascii=False))
    (reports / "corpus_audit.json").write_text(json.dumps({
        "directory": str(SRC), "run_timestamp": ts, "total_records": len(flat) + len(quarantine),
        "active_records": active, "removed_records": removed,
        "quarantined": len(quarantine), "validation_errors": val_errors[:200],
        "stub_domains": stub, "topic_distribution": dict(topics_reassigned.most_common()),
        "files": {fn: {"records": len(recs),
                       "active": sum(1 for r in recs if r.get("status") != "removed")}
                  for fn, recs in sorted(by_file.items())},
    }, indent=2, ensure_ascii=False))

    # human report
    lines = [
        f"# Corpus audit — {ts}", "",
        f"- Records before: {len(flat) + len(quarantine) + n_removed - n_removed}",
        f"- Active: {active} | Removed (dup): {removed} | Quarantined: {len(quarantine)}",
        f"- IDs migrated: {changed_ids} | Validation errors: {len(val_errors)}", "",
        "## Canonical topic distribution", "",
    ]
    for t, c in topics_reassigned.most_common(30):
        lines.append(f"- `{t}`: {c}")
    lines += ["", "## Stub domains (<50 active)", ""]
    for d, c in sorted(stub.items(), key=lambda kv: kv[1]):
        lines.append(f"- {d}: {c}")
    lines += ["", "## Duplicate groups", ""]
    for g in dup_groups:
        lines.append(f"- kept `{all_recs[g['kept']][1]['record_id']}` ({g['size']} members): {g['questions']}")
    if quarantine:
        lines += ["", "## Quarantined", ""]
        for q in quarantine:
            lines.append(f"- {q['file']} {q['old_record_id']}: {q['problems']}")
    if val_errors:
        lines += ["", "## Validation errors (first 50)", ""]
        lines += [f"- {e}" for e in val_errors[:50]]
    (reports / "corpus_audit_report.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"ts={ts} records={len(flat)} active={active} removed={removed} "
          f"quarantined={len(quarantine)} val_errors={len(val_errors)} dry={dry}")
    if val_errors[:10]:
        print("\n".join(val_errors[:10]))
    if dry:
        return 0
    if val_errors:
        print("VALIDATION FAILED — staging not promoted")
        return 1
    # promote
    for p in files:
        shutil.copyfile(staging / p.name, p)
    print(f"promoted {len(files)} files -> production")
    return 0

if __name__ == "__main__":
    sys.exit(main())
