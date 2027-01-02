from __future__ import annotations

import re

FETCH_LEVEL_MAP = {
    "internship": re.compile(r"\b(intern|internship|co.?op)\b", re.I),
    "new_grad": re.compile(r"\b(new.?grad|fresh.?grad|recent.?grad|graduate|campus|early.?career)\b", re.I),
    "junior": re.compile(r"\b(junior|jr\.?)\b", re.I),
    "entry_level": re.compile(r"\b(entry.?level|associate|engineer i|sde ?i|sde ?1)\b", re.I),
    "mid_level": re.compile(r"\b(mid.?level|engineer ii|sde2|software engineer 2)\b", re.I),
}

FETCH_ROLE_RE = re.compile(
    r"\b("
    r"software development engineer|software dev engineer|software engineer|software developer|sde|full.?stack|frontend|front.?end|backend|back.?end|"
    r"mobile|android|ios|flutter|react native|web developer|python|java|javascript|typescript|"
    r"golang|go developer|c\+\+|c#|dotnet|\.net|node\.?js|devops|platform engineer|site reliability|sre|"
    r"machine learning|ml engineer|data engineer|data scientist|qa engineer|test automation|"
    r"security engineer|cloud engineer|embedded software"
    r")\b",
    re.I,
)

# Coarse region *tier* — per-country granularity is the separate `country`
# field. Macro-regions, the way global platforms and AMER/EMEA/APAC corporate
# segmentation slice the world: North America, Latin America, Europe, MENA
# (Middle East & Africa — kept separate because the project's focus is there),
# APAC. There is deliberately NO 'us'/'canada' bucket — those are countries,
# offered in the country facet; NO separate 'south america' — that's part of
# LATAM, the global standard. First match wins, so order matters: NA and LATAM
# are unambiguous and go first; MENA before Europe (Türkiye / Cyprus / the
# Georgia name-clash all sit on the seam); APAC last.
FETCH_REGION_MAP = {
    "north_america": re.compile(
        r"\b(usa|u\.s\.a\.?|united states|us[- ]remote|"
        r"new york|nyc|california|texas|washington|seattle|austin|boston|"
        r"san francisco|los angeles|chicago|denver|atlanta|miami|san jose|"
        r"bay area|mountain view|palo alto|sunnyvale|bellevue|redmond|"
        r"canada|toronto|vancouver|montreal|ottawa|calgary|waterloo)\b",
        re.I,
    ),
    # Latin America — Mexico, Central & South America, the Caribbean.
    "latam": re.compile(
        r"\b(latam|latin america|south america|central america|caribbean|"
        r"mexico|m[eé]xico|guadalajara|monterrey|"
        r"brazil|brasil|s[ãa]o paulo|rio de janeiro|belo horizonte|"
        r"argentina|buenos aires|c[oó]rdoba|"
        r"colombia|bogot[aá]|medell[ií]n|chile|santiago|"
        r"peru|lima|uruguay|montevideo|costa rica|"
        r"ecuador|quito|guayaquil|panama|panam[aá]|dominican republic|santo domingo)\b",
        re.I,
    ),
    # MENA + wider Middle East / Africa. Checked BEFORE 'europe' so a Gulf /
    # North-Africa / sub-Saharan location resolves here instead of folding into
    # Europe. Kept deliberately broad (Gulf, Levant, North Africa, plus the
    # main sub-Saharan tech hubs) because the region's employers — Careem,
    # Tamara, Thndr, Jumia, Flutterwave, Paystack — span all of it.
    "mena": re.compile(
        r"\b(mena|menat|gcc|middle east|gulf|north africa|maghreb|africa|"
        r"uae|u\.a\.e\.?|united arab emirates|dubai|abu dhabi|sharjah|ajman|difc|"
        r"saudi|saudi arabia|ksa|riyadh|jeddah|jiddah|dammam|khobar|dhahran|neom|"
        r"qatar|doha|kuwait|bahrain|manama|oman|muscat|"
        r"jordan|amman|lebanon|beirut|palestine|ramallah|gaza|iraq|baghdad|erbil|"
        r"israel|tel aviv|jerusalem|herzliya|haifa|yokneam|"
        r"egypt|cairo|alexandria|giza|maadi|"
        r"morocco|casablanca|rabat|marrakech|algeria|algiers|tunisia|tunis|libya|tripoli|"
        r"turkey|t[üu]rkiye|istanbul|ankara|izmir|"
        r"nigeria|lagos|abuja|kenya|nairobi|ghana|accra|"
        r"south africa|johannesburg|cape town|pretoria|durban|"
        r"rwanda|kigali|uganda|kampala|tanzania|dar es salaam|"
        r"ethiopia|addis ababa|senegal|dakar|c[oô]te d.?ivoire|ivory coast|abidjan)\b",
        re.I,
    ),
    # Europe — was 'emea'; MENA has its own bucket above, so this is Europe
    # proper (EU + UK + EFTA + the Balkans).
    "europe": re.compile(
        r"\b(emea|europe|european union|"
        r"uk|u\.k\.|united kingdom|england|scotland|wales|london|manchester|"
        r"ireland|dublin|germany|deutschland|berlin|munich|m[üu]nchen|hamburg|frankfurt|"
        r"france|paris|lyon|netherlands|amsterdam|rotterdam|"
        r"spain|madrid|barcelona|portugal|lisbon|porto|italy|milan|rome|"
        r"poland|warsaw|krakow|sweden|stockholm|norway|oslo|denmark|copenhagen|"
        r"finland|helsinki|belgium|brussels|switzerland|zurich|geneva|"
        r"austria|vienna|czechia|czech republic|prague|romania|bucharest|"
        r"greece|athens|hungary|budapest|ukraine|kyiv|kiev|lviv|"
        r"luxembourg|estonia|tallinn|lithuania|vilnius|latvia|riga|"
        r"bulgaria|sofia|croatia|zagreb|serbia|belgrade|"
        r"slovakia|bratislava|slovenia|ljubljana|cyprus|nicosia|malta|valletta|"
        r"iceland|reykjav[ií]k)\b",
        re.I,
    ),
    # Asia-Pacific — South, East & South-East Asia plus Oceania. Checked last;
    # leans on country words over bare cities (Melbourne is also in Florida).
    "apac": re.compile(
        r"\b(apac|apj|asia.?pacific|asia|oceania|south.?east asia|"
        r"india|bengaluru|bangalore|hyderabad|mumbai|pune|gurgaon|gurugram|noida|chennai|delhi|"
        r"pakistan|karachi|lahore|islamabad|bangladesh|dhaka|sri lanka|colombo|"
        r"singapore|japan|tokyo|osaka|kyoto|south korea|seoul|"
        r"china|beijing|shanghai|shenzhen|guangzhou|hangzhou|hong kong|taiwan|taipei|"
        r"indonesia|jakarta|philippines|manila|cebu|vietnam|hanoi|ho chi minh|"
        r"thailand|bangkok|malaysia|kuala lumpur|"
        r"australia|sydney|melbourne|brisbane|perth|canberra|new zealand|auckland|wellington)\b",
        re.I,
    ),
}

FETCH_REMOTE_RE = re.compile(r"\b(remote|worldwide|global|fully remote|anywhere)\b", re.I)
FETCH_HYBRID_RE = re.compile(r"\bhybrid\b", re.I)

FETCH_COUNTRY_MARK_MAP = [
    (re.compile(r"\b(canada|toronto|vancouver|montreal|ottawa|calgary|surrey|brampton|ontario|bc)\b", re.I), "Canada"),
    (re.compile(r"\b(united states|usa|\bUS\b|new york|california|texas|washington|seattle|austin|boston|san francisco|los angeles|chicago|denver|atlanta|miami|nyc|fulton|el segundo|san jose|waltham|lehi|sunnyvale)\b", re.I), "United States"),
    (re.compile(r"\b(united kingdom|uk|england|london|reading)\b", re.I), "United Kingdom"),
    (re.compile(r"\b(germany|berlin|munich|nuremberg|pforzheim|frankfurt|hamburg)\b", re.I), "Germany"),
    (re.compile(r"\b(france|paris)\b", re.I), "France"),
    (re.compile(r"\b(netherlands|amsterdam)\b", re.I), "Netherlands"),
    (re.compile(r"\b(sweden|stockholm)\b", re.I), "Sweden"),
    (re.compile(r"\b(ireland|dublin)\b", re.I), "Ireland"),
    (re.compile(r"\b(italy|milan|rome)\b", re.I), "Italy"),
    (re.compile(r"\b(spain|madrid|barcelona)\b", re.I), "Spain"),
    (re.compile(r"\b(portugal|lisbon|porto)\b", re.I), "Portugal"),
    (re.compile(r"\b(switzerland|zurich|geneva)\b", re.I), "Switzerland"),
    (re.compile(r"\b(poland|warsaw|krakow)\b", re.I), "Poland"),
    (re.compile(r"\b(united arab emirates|u\.a\.e\.?|uae|dubai|abu dhabi|sharjah|ajman|ras al khaimah|difc)\b", re.I), "United Arab Emirates"),
    (re.compile(r"\b(saudi|saudi arabia|ksa|riyadh|jeddah|jiddah|dammam|khobar|dhahran|mecca|makkah|medina|madinah|neom)\b", re.I), "Saudi Arabia"),
    (re.compile(r"\b(qatar|doha)\b", re.I), "Qatar"),
    (re.compile(r"\b(kuwait)\b", re.I), "Kuwait"),
    (re.compile(r"\b(bahrain|manama)\b", re.I), "Bahrain"),
    (re.compile(r"\b(oman|muscat)\b", re.I), "Oman"),
    (re.compile(r"\b(jordan|amman)\b", re.I), "Jordan"),
    (re.compile(r"\b(lebanon|beirut)\b", re.I), "Lebanon"),
    (re.compile(r"\b(palestine|ramallah|gaza|nablus|west bank)\b", re.I), "Palestine"),
    (re.compile(r"\b(iraq|baghdad|erbil|basra)\b", re.I), "Iraq"),
    (re.compile(r"\b(israel|tel aviv|jerusalem|herzliya|haifa|yokneam)\b", re.I), "Israel"),
    (re.compile(r"\b(egypt|cairo|new cairo|alexandria|giza|maadi|smart village|6th of october|sheikh zayed)\b", re.I), "Egypt"),
    (re.compile(r"\b(morocco|casablanca|rabat|marrakech|marrakesh|tangier)\b", re.I), "Morocco"),
    (re.compile(r"\b(algeria|algiers|oran)\b", re.I), "Algeria"),
    (re.compile(r"\b(turkey|t[üu]rkiye|istanbul|ankara|izmir)\b", re.I), "Turkey"),
    (re.compile(r"\b(nigeria|lagos|abuja)\b", re.I), "Nigeria"),
    (re.compile(r"\b(kenya|nairobi|mombasa)\b", re.I), "Kenya"),
    (re.compile(r"\b(ghana|accra)\b", re.I), "Ghana"),
    (re.compile(r"\b(south africa|johannesburg|cape town|pretoria|durban)\b", re.I), "South Africa"),
    (re.compile(r"\b(tunisia|tunis)\b", re.I), "Tunisia"),
    # Wider Europe
    (re.compile(r"\b(belgium|brussels|antwerp)\b", re.I), "Belgium"),
    (re.compile(r"\b(norway|oslo)\b", re.I), "Norway"),
    (re.compile(r"\b(denmark|copenhagen)\b", re.I), "Denmark"),
    (re.compile(r"\b(finland|helsinki)\b", re.I), "Finland"),
    (re.compile(r"\b(austria|vienna)\b", re.I), "Austria"),
    (re.compile(r"\b(czechia|czech republic|prague)\b", re.I), "Czechia"),
    (re.compile(r"\b(romania|bucharest|cluj)\b", re.I), "Romania"),
    (re.compile(r"\b(greece|athens)\b", re.I), "Greece"),
    (re.compile(r"\b(hungary|budapest)\b", re.I), "Hungary"),
    (re.compile(r"\b(ukraine|kyiv|kiev|lviv)\b", re.I), "Ukraine"),
    # APAC
    (re.compile(r"\b(india|bengaluru|bangalore|hyderabad|mumbai|pune|gurgaon|gurugram|noida|chennai|delhi|new delhi)\b", re.I), "India"),
    (re.compile(r"\b(pakistan|karachi|lahore|islamabad)\b", re.I), "Pakistan"),
    (re.compile(r"\b(bangladesh|dhaka)\b", re.I), "Bangladesh"),
    (re.compile(r"\bsingapore\b", re.I), "Singapore"),
    (re.compile(r"\b(japan|tokyo|osaka|kyoto)\b", re.I), "Japan"),
    (re.compile(r"\b(south korea|seoul)\b", re.I), "South Korea"),
    (re.compile(r"\b(china|beijing|shanghai|shenzhen|guangzhou|hangzhou)\b", re.I), "China"),
    (re.compile(r"\bhong kong\b", re.I), "Hong Kong"),
    (re.compile(r"\b(taiwan|taipei)\b", re.I), "Taiwan"),
    (re.compile(r"\b(indonesia|jakarta)\b", re.I), "Indonesia"),
    (re.compile(r"\b(philippines|manila|cebu)\b", re.I), "Philippines"),
    (re.compile(r"\b(vietnam|hanoi|ho chi minh)\b", re.I), "Vietnam"),
    (re.compile(r"\b(thailand|bangkok)\b", re.I), "Thailand"),
    (re.compile(r"\b(malaysia|kuala lumpur)\b", re.I), "Malaysia"),
    (re.compile(r"\b(australia|sydney|melbourne|brisbane|perth|canberra)\b", re.I), "Australia"),
    (re.compile(r"\b(new zealand|auckland|wellington)\b", re.I), "New Zealand"),
    # LATAM
    (re.compile(r"\b(brazil|brasil|s[aã]o paulo|rio de janeiro|belo horizonte)\b", re.I), "Brazil"),
    (re.compile(r"\b(mexico|méxico|mexico city|guadalajara|monterrey)\b", re.I), "Mexico"),
    (re.compile(r"\b(argentina|buenos aires|c[oó]rdoba)\b", re.I), "Argentina"),
    (re.compile(r"\b(colombia|bogot[aá]|medell[ií]n)\b", re.I), "Colombia"),
    (re.compile(r"\b(chile|santiago)\b", re.I), "Chile"),
    (re.compile(r"\b(peru|lima)\b", re.I), "Peru"),
    (re.compile(r"\b(uruguay|montevideo)\b", re.I), "Uruguay"),
    (re.compile(r"\bcosta rica\b", re.I), "Costa Rica"),
    (re.compile(r"\b(ecuador|quito|guayaquil)\b", re.I), "Ecuador"),
    (re.compile(r"\b(panama|panam[aá])\b", re.I), "Panama"),
    (re.compile(r"\b(dominican republic|santo domingo)\b", re.I), "Dominican Republic"),
    # Wider Europe (EU-27 + EFTA + Balkans) not covered above
    (re.compile(r"\b(luxembourg)\b", re.I), "Luxembourg"),
    (re.compile(r"\b(estonia|tallinn)\b", re.I), "Estonia"),
    (re.compile(r"\b(lithuania|vilnius|kaunas)\b", re.I), "Lithuania"),
    (re.compile(r"\b(latvia|riga)\b", re.I), "Latvia"),
    (re.compile(r"\b(bulgaria|sofia|plovdiv)\b", re.I), "Bulgaria"),
    (re.compile(r"\b(croatia|zagreb|split)\b", re.I), "Croatia"),
    (re.compile(r"\b(serbia|belgrade|novi sad)\b", re.I), "Serbia"),
    (re.compile(r"\b(slovakia|bratislava)\b", re.I), "Slovakia"),
    (re.compile(r"\b(slovenia|ljubljana)\b", re.I), "Slovenia"),
    (re.compile(r"\b(cyprus|nicosia|limassol)\b", re.I), "Cyprus"),
    (re.compile(r"\b(malta|valletta)\b", re.I), "Malta"),
    (re.compile(r"\b(iceland|reykjav[ií]k)\b", re.I), "Iceland"),
    # More Africa / MENA tech hubs
    (re.compile(r"\b(rwanda|kigali)\b", re.I), "Rwanda"),
    (re.compile(r"\b(uganda|kampala)\b", re.I), "Uganda"),
    (re.compile(r"\b(tanzania|dar es salaam)\b", re.I), "Tanzania"),
    (re.compile(r"\b(ethiopia|addis ababa)\b", re.I), "Ethiopia"),
    (re.compile(r"\b(senegal|dakar)\b", re.I), "Senegal"),
    (re.compile(r"\b(c[oô]te d.?ivoire|ivory coast|abidjan)\b", re.I), "Côte d'Ivoire"),
    (re.compile(r"\b(libya|tripoli)\b", re.I), "Libya"),
    # More APAC
    (re.compile(r"\b(sri lanka|colombo)\b", re.I), "Sri Lanka"),
]

PUBLIC_LEVEL_PATTERNS = {
    "internship": re.compile(r"\b(intern|internship|co.?op)\b", re.I),
    "new_grad": re.compile(r"\b(new.?grad|fresh.?grad|recent.?grad|graduate|campus|early.?career)\b", re.I),
    "junior": re.compile(r"\b(junior|jr\.?)\b", re.I),
    "entry_level": re.compile(r"\b(entry.?level|associate|engineer i\b|sde ?i\b|sde ?1\b)\b", re.I),
    "mid_level": re.compile(r"\b(mid.?level|engineer ii|sde2|software engineer 2)\b", re.I),
}

# Senior / leadership / highly-experienced markers. A title carrying one of
# these is above this project's internship–mid scope; detect_level() maps it
# to "mid_level" (the "…and above" bucket) rather than letting a stray
# "Engineer I" / "Associate" token elsewhere in the same title read as
# entry-level — the exact bug behind "Senior Software Engineer I" being
# classified entry_level.
SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|director|head\s+of|vp|"
    r"vice\s+president|distinguished|fellow|architect|executive|"
    r"experienced|expert|team\s+lead|tech\s+lead|group\s+lead)\b",
    re.I,
)

# Unambiguous early-career words. If one of these is in the title it wins
# outright, even over a "senior" token — "Senior" next to "Intern"/"New Grad"
# is a contradiction that in practice means the early-career word.
_EARLY_CAREER_LEVELS = ("internship", "new_grad", "junior")


def detect_level(title, level_map=None, *, default="unknown"):
    """Career level from a job title — **senior-aware**.

    Resolution order:
      1. an explicit intern / new-grad / junior word  → that level
      2. a senior / lead / staff / principal / manager title  → "mid_level"
      3. the remaining entry_level / mid_level title patterns
      4. otherwise `default`

    `level_map` defaults to FETCH_LEVEL_MAP (curated layer). The public layer
    passes PUBLIC_LEVEL_PATTERNS and `default="other"`.
    """
    title = title or ""
    level_map = level_map or FETCH_LEVEL_MAP
    for lvl in _EARLY_CAREER_LEVELS:
        rx = level_map.get(lvl)
        if rx and rx.search(title):
            return lvl
    if SENIOR_TITLE_RE.search(title):
        return "mid_level"
    for lvl in ("entry_level", "mid_level"):
        rx = level_map.get(lvl)
        if rx and rx.search(title):
            return lvl
    return default

PUBLIC_ROLE_PATTERNS = {
    "full_stack": re.compile(r"\bfull.?stack\b", re.I),
    "backend": re.compile(r"\bback.?end\b", re.I),
    "frontend": re.compile(r"\bfront.?end\b", re.I),
    # Whole-word groups: the old `\bmobile|android|ios|…\b` only anchored the
    # first/last alternative, so "ios" matched inside "PlayStation Studios" and
    # "Scenarios", and "sre"/"infra" inside longer words.
    "mobile": re.compile(r"\b(?:mobile|android|ios|react native|flutter)\b", re.I),
    "platform": re.compile(r"\bplatform engineer|platform\b", re.I),
    "infrastructure": re.compile(r"\b(?:infrastructure|infra|site reliability|sre|devops)\b", re.I),
    "security": re.compile(r"\bsecurity\b", re.I),
    "machine_learning": re.compile(r"\bmachine learning|ml engineer|data engineer|data scientist\b", re.I),
    "software_engineer": re.compile(
        r"\bsoftware engineer|\bsoftware developer|\bsoftware (?:development|dev) engineer"
        r"|\bsde\b|\bswe\b|\bapplication (?:software )?engineer|\bapplications engineer",
        re.I,
    ),
}

# Titles that are unambiguously software work but carry none of the words
# above — "Java Developer", "QA Engineer", "Cloud Engineer", "Engineer II,
# Software". Before this they fell through to `other_swe` and were dropped by
# the public layer. Deliberately narrow: a bare "Engineer"/"Programmer" is NOT
# enough (SpaceX/Schneider-style boards are full of CNC Programmers, Build
# Engineers, Test Engineers that are manufacturing/hardware). Each pattern
# names a software signal; PUBLIC_EXTRA_SOFTWARE_EXCLUDE then vetoes hardware
# / manufacturing context so "Hardware Test Automation Engineer" stays out.
_STACK = (
    r"java|python|golang|javascript|typescript|node\.?js|react|angular|vue(?:\.js)?|\.net|dotnet|c#|c\+\+|"
    r"php|ruby|rails|scala|kotlin|rust|django|laravel|abap|wordpress|drupal|salesforce|unity|unreal"
)
PUBLIC_EXTRA_SOFTWARE_PATTERNS = [
    # "<stack> [<word>] Developer/Engineer/Programmer"  (Java Developer, Python Backend…)
    re.compile(rf"(?<![\w.])(?:{_STACK})(?![\w#+])(?:\W+\w+){{0,2}}?\W+(?:developer|engineer|programmer)\b", re.I),
    re.compile(r"\bgo(?:lang)?\s+(?:developer|engineer)\b", re.I),
    # Game/graphics programmers (but never CNC/CMM/EDM — they have no software word).
    re.compile(r"\b(?:game|gameplay|engine|graphics|rendering|tools|animation|ui)\s+programmer\b", re.I),
    re.compile(r"\bweb\s+(?:developer|engineer)\b|\bapps?\s+developer\b|\bapplications?\s+developer\b", re.I),
    re.compile(r"\bsdk\s+(?:developer|engineer)\b|\bsdet\b|\bcompiler\s+engineer\b", re.I),
    # "Software Test Engineer", "Embedded Software Design Engineer", "Software Architect"
    re.compile(r"\b(?:software|sw)\b(?:\W+\w+){0,3}?\W+(?:engineer|developer|architect|tester)\b", re.I),
    # "Engineer II, Software" / "New Graduate Engineer, Embedded Software Design"
    re.compile(r"\bengineer\b[^,()]*,\s*(?:\w+\s+){0,2}software\b", re.I),
    re.compile(r"\bqa\s+(?:automation\s+)?engineer\b|\bautomation\s+(?:qa|test)\s+engineer\b|\bquality assurance\s+(?:automation\s+)?engineer\b", re.I),
    re.compile(r"\bcloud\s+(?:devsecops\s+)?engineer\b|\bdevsecops\b", re.I),
    # A bare "Developer" / "Senior Developer" (not Business/Developer Advocate/Relations…).
    re.compile(
        r"^(?:(?:senior|junior|lead|staff|principal|sr\.?|jr\.?|associate|intern)\s+)*developer\b"
        r"(?!\s+(?:advocate|relations?|engagement|experience|success|gtm|technology|marketing))",
        re.I,
    ),
]

PUBLIC_EXTRA_SOFTWARE_EXCLUDE = re.compile(
    r"\bhardware\b|\bmanufacturing\b|\bmechanical\b|\belectrical\b|\bcivil\b|\bchemical\b|\bstructural\b"
    r"|\bpropulsion\b|\bavionics\b|\bfacilit|\bproduction\b|\btechnician\b|\bcnc\b|\bcmm\b|\bedm\b"
    r"|\bbusiness developer\b|\bdeveloper (?:advocate|relations?)\b|\bfood\b|\bmanager\b|\bdirector\b"
    r"|\bcustomer\b|\bfield\b|\bcommissioning\b",
    re.I,
)


def is_extra_software_title(title):
    """True for a title that's plainly software work but missed by every
    PUBLIC_ROLE_PATTERNS discipline (see PUBLIC_EXTRA_SOFTWARE_PATTERNS)."""
    if PUBLIC_EXTRA_SOFTWARE_EXCLUDE.search(title):
        return False
    return any(p.search(title) for p in PUBLIC_EXTRA_SOFTWARE_PATTERNS)


# Tech disciplines beyond software engineering. The public layer publishes
# these only for Egypt, where coverage is thin enough that leaving out a data,
# AI, security or testing role loses more than it saves; everywhere else
# is_software_job stays as strict as before. Tuned on 478 real titles from
# Egyptian boards (PwC ETIC, Hitachi, Valeo, Nawy, Bosta, …), 2027-01-02.
_WIDER_TECH_PATTERNS = [
    re.compile(
        r"\b(?:ai|ml|genai|llm|nlp|computer vision|data|big data|bi|business intelligence|analytics|integration"
        r"|low.?code|network|embedded|automation test(?:ing)?|test(?:ing)? automation|machine learning)"
        r"(?:\s+evaluation)?\s+(?:engineer(?:ing)?|developer|architect|scientist|model?ler)\b", re.I),
    re.compile(r"\bdata (?:analyst|scientist)\b|\bcustom development\b", re.I),
    re.compile(r"\bdeveloper\b(?!['’]?s?\s+(?:relation|advocate|account|partner|sales|success|solutions))", re.I),
    re.compile(r"\bcyber.?security\b|\b(?:information|network|application|cloud|ot|it) security\b"
               r"|\bethical hack|\bpenetration test|\bsoc analyst\b", re.I),
    re.compile(r"\bsoftware (?:ai )?test(?:ing|er)?\b|\b(?:qa|qc|automation|manual|dynamics|salesforce) test(?:ing|er)\b", re.I),
    re.compile(r"\b(?:technical|solutions?|software|cloud|devops) architect", re.I),
    re.compile(r"\bsoftware engineer\b|\b(?:abap|fiori|umbraco)\b|\b(?:oracle|dynamics f&o) technical\b", re.I),
    re.compile(r"\bdatabase (?:administrator|engineer)\b|\bsystems? administrator\b", re.I),
]
_WIDER_TECH_EXCLUDE = re.compile(
    r"\b(?:hardware|mechanical|electrical|civil|commissioning|site|pre-?sales|sales|marketing|business developer"
    r"|real estate|property|data entry|data collector|auditor)\b", re.I)


def is_wider_tech_title(title):
    """True for a data / AI / security / testing / architecture title."""
    return not _WIDER_TECH_EXCLUDE.search(title) and any(p.search(title) for p in _WIDER_TECH_PATTERNS)


PUBLIC_SOFTWARE_ROLE_TYPES = {
    "software_engineer",
    "full_stack",
    "backend",
    "frontend",
    "mobile",
    "platform",
    "infrastructure",
}

PUBLIC_NON_SOFTWARE_TITLE_PATTERNS = [
    re.compile(r"\bsecurity\b", re.I),
    re.compile(r"\bmachine learning\b|\bml engineer\b|\bdata scientist\b|\bdata engineer\b", re.I),
    re.compile(r"\bsolutions? engineer\b", re.I),
    re.compile(r"\bpresales?\b|\bsales\b", re.I),
    re.compile(r"\bproduct manager\b|\bprogram manager\b", re.I),
    re.compile(r"\banalyst\b|\bconsultant\b", re.I),
    re.compile(r"\bsupport\b|\bcustomer success\b|\btechnical support\b", re.I),
    re.compile(r"\bcompliance\b|\boperations\b", re.I),
]


def detect_region(location):
    """Coarse region *tier* from a free-text location string — the macro-region
    the role sits in, not its country (that's the separate `country` field).

    Buckets: 'north_america' | 'latam' | 'europe' | 'mena' | 'apac' | 'remote'
    | 'unknown'. There is no 'us'/'canada' bucket (countries, not regions) and
    no 'south america' (part of 'latam'). 'mena' (Middle East & Africa —
    including sub-Saharan) is matched before 'europe'. Shared by both collector
    layers so 'region' means the same thing everywhere it's published.
    """
    if FETCH_REMOTE_RE.search(location):
        return "remote"
    for region, rx in FETCH_REGION_MAP.items():
        if rx.search(location):
            return region
    return "unknown"


# Name -> ISO-3166-1 alpha-2, for country_flag(). Only the countries
# FETCH_COUNTRY_MARK_MAP can actually produce need an entry here.
_COUNTRY_ISO2 = {
    "United States": "US", "Canada": "CA", "United Kingdom": "GB", "Ireland": "IE",
    "Germany": "DE", "France": "FR", "Netherlands": "NL", "Belgium": "BE",
    "Sweden": "SE", "Norway": "NO", "Denmark": "DK", "Finland": "FI",
    "Italy": "IT", "Spain": "ES", "Portugal": "PT", "Switzerland": "CH",
    "Austria": "AT", "Poland": "PL", "Czechia": "CZ", "Romania": "RO",
    "Greece": "GR", "Hungary": "HU", "Ukraine": "UA",
    "United Arab Emirates": "AE", "Saudi Arabia": "SA", "Qatar": "QA",
    "Kuwait": "KW", "Bahrain": "BH", "Oman": "OM", "Jordan": "JO",
    "Lebanon": "LB", "Palestine": "PS", "Iraq": "IQ", "Israel": "IL",
    "Egypt": "EG", "Morocco": "MA", "Algeria": "DZ", "Tunisia": "TN", "Turkey": "TR",
    "Nigeria": "NG", "Kenya": "KE", "Ghana": "GH", "South Africa": "ZA",
    "India": "IN", "Pakistan": "PK", "Bangladesh": "BD", "Singapore": "SG",
    "Japan": "JP", "South Korea": "KR", "China": "CN", "Hong Kong": "HK",
    "Taiwan": "TW", "Indonesia": "ID", "Philippines": "PH", "Vietnam": "VN",
    "Thailand": "TH", "Malaysia": "MY", "Australia": "AU", "New Zealand": "NZ",
    "Brazil": "BR", "Mexico": "MX", "Argentina": "AR", "Colombia": "CO",
    "Chile": "CL", "Peru": "PE", "Uruguay": "UY", "Costa Rica": "CR",
    "Ecuador": "EC", "Panama": "PA", "Dominican Republic": "DO",
    "Luxembourg": "LU", "Estonia": "EE", "Lithuania": "LT", "Latvia": "LV",
    "Bulgaria": "BG", "Croatia": "HR", "Serbia": "RS", "Slovakia": "SK",
    "Slovenia": "SI", "Cyprus": "CY", "Malta": "MT", "Iceland": "IS",
    "Rwanda": "RW", "Uganda": "UG", "Tanzania": "TZ", "Ethiopia": "ET",
    "Senegal": "SN", "Côte d'Ivoire": "CI", "Libya": "LY", "Sri Lanka": "LK",
}


def detect_country(location):
    """Country name from a free-text location string, or 'Remote'/'Unknown'.
    Shared by both layers (was curated-only in fetch.py) so the site's country
    filter can offer MENA / APAC / LATAM countries, not just the EU-skewed
    curated set. Same first-match-wins pass over FETCH_COUNTRY_MARK_MAP the
    curated layer always used."""
    location = location or ""
    for rx, country in FETCH_COUNTRY_MARK_MAP:
        if rx.search(location):
            return country
    if FETCH_REMOTE_RE.search(location):
        return "Remote"
    return "Unknown"


_ISO2_COUNTRY = {code: name for name, code in _COUNTRY_ISO2.items()}


def country_from_iso2(code):
    """'EG' -> 'Egypt' — the inverse of _COUNTRY_ISO2, for ATS feeds that
    only give an ISO alpha-2 country code (Recruitera). '' when unmapped."""
    return _ISO2_COUNTRY.get((code or "").strip().upper(), "")


def country_flag(country):
    """The flag emoji for a country name from detect_country(), or '' when
    there's no clean mapping ('Remote'/'Unknown'/anything unrecognised). Built
    from Unicode regional-indicator symbols — no image, no network, renders
    the same in light and dark."""
    iso2 = _COUNTRY_ISO2.get((country or "").strip())
    if not iso2:
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso2)


def detect_role_type(title):
    """Engineering discipline detected from a job title. Shared by both
    layers — previously duplicated as a near-identical function inside
    public_sources.py.
    """
    if PUBLIC_ROLE_PATTERNS["full_stack"].search(title):
        return "full_stack"
    if PUBLIC_ROLE_PATTERNS["backend"].search(title):
        return "backend"
    if PUBLIC_ROLE_PATTERNS["frontend"].search(title):
        return "frontend"
    if PUBLIC_ROLE_PATTERNS["mobile"].search(title):
        return "mobile"
    if PUBLIC_ROLE_PATTERNS["platform"].search(title):
        return "platform"
    if PUBLIC_ROLE_PATTERNS["infrastructure"].search(title):
        return "infrastructure"
    if PUBLIC_ROLE_PATTERNS["security"].search(title):
        return "security"
    if PUBLIC_ROLE_PATTERNS["machine_learning"].search(title):
        return "machine_learning"
    if PUBLIC_ROLE_PATTERNS["software_engineer"].search(title):
        return "software_engineer"
    if is_extra_software_title(title):
        return "software_engineer"
    return "other_swe"


# ---------------------------------------------------------------------------
# Job-description facet detection — tech stack, work authorisation, salary.
#
# Backlog items B3 / B4 / B5 (docs/WEBSITE-VISION-PLAN.html §11). Every
# detector here is STRICT-POSITIVE: a facet is reported only when the source
# text says so in as many words. Missing a real signal is acceptable;
# asserting one that isn't there breaks the project's no-fabrication rule.
# Callers merge the returned dict into a record and only ever ADD keys that
# are present — a facet the text doesn't mention stays absent, never False-
# by-default (except the two "…_sponsorship: false" / "degree_required:
# false" cases, which are themselves explicit statements in the text).
# ---------------------------------------------------------------------------

# Canonical display tag -> pattern. Ordered so a more specific tech is tested
# before the token it contains ("React Native" before "React"); the first
# lookup that hits wins and the rest of that family is skipped.
TECH_TAG_PATTERNS = [
    ("React Native", re.compile(r"\breact[ -]native\b", re.I)),
    ("React", re.compile(r"\breact(?:\.?js)?\b(?!\s+native)", re.I)),
    ("Next.js", re.compile(r"\bnext\.js\b", re.I)),
    ("Vue.js", re.compile(r"\bvue(?:\.?js)?\b", re.I)),
    ("Angular", re.compile(r"\bangular(?:js)?\b", re.I)),
    ("Svelte", re.compile(r"\bsvelte(?:kit)?\b", re.I)),
    ("Node.js", re.compile(r"\bnode\.?js\b", re.I)),
    ("TypeScript", re.compile(r"\btype[ -]?script\b", re.I)),
    ("JavaScript", re.compile(r"\bjava[ -]?script\b|\bes6\b", re.I)),
    ("Python", re.compile(r"\bpython\b", re.I)),
    ("Django", re.compile(r"\bdjango\b", re.I)),
    ("Flask", re.compile(r"\bflask\b", re.I)),
    ("FastAPI", re.compile(r"\bfast[ ]?api\b", re.I)),
    ("Java", re.compile(r"\bjava\b(?!\s*script)", re.I)),
    ("Spring", re.compile(r"\bspring\s*(?:boot|framework|mvc|cloud)\b", re.I)),
    ("Kotlin", re.compile(r"\bkotlin\b", re.I)),
    ("Swift", re.compile(r"\bswift\s?ui\b|\bswift\b(?=\s*(?:developer|engineer|programming|programmer|language|code\b))", re.I)),
    ("Objective-C", re.compile(r"\bobjective[ -]?c\b", re.I)),
    ("Go", re.compile(
        r"\bgolang\b"
        r"|\b(?:in|with|using|know|knows|learn)\s+go\b"
        r"|\bwritten\s+in\s+go\b"
        r"|\bgo\s*\(\s*golang\s*\)"
        r"|\bgo\s+lang\b"
        r"|\bgo\b(?=\s+(?:developer|engineer|programmer|programming|routines?|micro-?services?|services)\b)"
        r"|[,/]\s*go\s*[,/]"
        # "…, Go." / "TypeScript and Go;" — Go as the tail of a tech list:
        # only when it's immediately closed by list punctuation or end, which
        # rules out prose like "and go home".
        r"|\b(?:and|or|,|/)\s*go\b(?=\s*[.,;)/]|\s*$)",
        re.I,
    )),
    ("Rust", re.compile(r"\brust\b(?!\s*(?:belt|ic|y|ling))", re.I)),
    ("C++", re.compile(r"c\+\+", re.I)),
    ("C#", re.compile(r"\bc#|\bc[ -]sharp\b", re.I)),
    (".NET", re.compile(r"\.net\b|\bdotnet\b|\basp\.net\b", re.I)),
    ("Ruby on Rails", re.compile(r"\bruby[ -]on[ -]rails\b|\brails\b", re.I)),
    ("Ruby", re.compile(r"\bruby\b(?!\s*on\s*rails)", re.I)),
    ("PHP", re.compile(r"\bphp\b|\blaravel\b", re.I)),
    ("Scala", re.compile(r"\bscala\b", re.I)),
    ("Elixir", re.compile(r"\belixir\b|\bphoenix framework\b", re.I)),
    ("GraphQL", re.compile(r"\bgraph[ ]?ql\b", re.I)),
    ("gRPC", re.compile(r"\bgrpc\b", re.I)),
    ("Kubernetes", re.compile(r"\bkubernetes\b|\bk8s\b", re.I)),
    ("Docker", re.compile(r"\bdocker\b|\bcontainerd\b", re.I)),
    ("Terraform", re.compile(r"\bterraform\b", re.I)),
    ("AWS", re.compile(r"\baws\b|\bamazon web services\b", re.I)),
    ("GCP", re.compile(r"\bgcp\b|\bgoogle cloud\b", re.I)),
    ("Azure", re.compile(r"\bazure\b", re.I)),
    ("PostgreSQL", re.compile(r"\bpostgres(?:ql)?\b", re.I)),
    ("MySQL", re.compile(r"\bmysql\b", re.I)),
    ("MongoDB", re.compile(r"\bmongo(?:db)?\b", re.I)),
    ("Redis", re.compile(r"\bredis\b", re.I)),
    ("Elasticsearch", re.compile(r"\belastic\s?search\b|\bopensearch\b", re.I)),
    ("Kafka", re.compile(r"\bkafka\b", re.I)),
    ("Spark", re.compile(r"\bapache spark\b|\bpy[ ]?spark\b", re.I)),
    ("TensorFlow", re.compile(r"\btensor[ ]?flow\b", re.I)),
    ("PyTorch", re.compile(r"\bpy[ ]?torch\b", re.I)),
    ("SQL", re.compile(r"\bsql\b", re.I)),
]

# Families sharing a base token: once the base is emitted we don't also want
# the parent framework unless it matched on its own terms. Handled inline in
# detect_tech_tags via first-match-wins over the ordered list above, so no
# extra structure is needed here — this list is just documentation of intent.

_VISA_NEGATIVE_RE = re.compile(
    r"\b(?:no|not|unable|cannot|can['’]?t|will\s+not|won['’]?t|do(?:es)?\s+not|are\s+not\s+able)\b"
    r"[^.\n]{0,40}\b(?:sponsor(?:ship)?|visa)\b"
    r"|\bwithout\s+(?:visa\s+)?sponsorship\b"
    r"|\bsponsorship\s+(?:is\s+)?not\s+(?:available|offered|provided)\b"
    r"|\bnot\s+(?:able|eligible)\s+to\s+sponsor\b"
    r"|\bmust\s+(?:be\s+)?(?:legally\s+)?authoriz|authoris\w*\s+to\s+work[^.\n]{0,40}\bwithout\b",
    re.I,
)
_VISA_POSITIVE_RE = re.compile(
    r"\bvisa\s+sponsorship\b"
    r"|\bsponsor(?:ship)?\s+(?:a\s+|the\s+)?(?:visa|work\s+permit|candidates?|applicants?|employees?)\b"
    r"|\bwill(?:ing\s+to)?\s+sponsor\b"
    r"|\bsponsorship\s+(?:is\s+)?(?:available|offered|provided)\b"
    r"|\bwe\s+(?:can\s+|do\s+|will\s+)?sponsor\b"
    r"|\bh-?1b\s+sponsor"
    r"|\bvisa\s+support\b|\brelocation\s+and\s+visa\b"
    r"|\beligible\s+for\s+(?:visa\s+)?sponsorship\b"
    r"|\bprovide\s+(?:visa\s+)?sponsorship\b",
    re.I,
)

_NO_DEGREE_RE = re.compile(
    r"\bno\s+degree\s+(?:required|necessary|needed)\b"
    r"|\bdegree\s+(?:is\s+)?not\s+(?:required|necessary|needed)\b"
    r"|\bwithout\s+a\s+(?:college\s+|university\s+)?degree\b"
    r"|\bin\s+lieu\s+of\s+a\s+degree\b"
    r"|\bor\s+equivalent\s+practical\s+experience\b"
    r"|\bdo(?:es)?\s+not\s+require\s+a\s+degree\b"
    r"|\bdegree[- ]optional\b",
    re.I,
)
_DEGREE_REQUIRED_RE = re.compile(
    r"\b(?:bachelor['’]?s?|master['’]?s?|b\.?s\.?c?\.?|m\.?s\.?c?\.?|ph\.?\s?d\.?|bs/ms|undergraduate\s+degree)\b"
    r"[^.\n]{0,60}\b(?:is\s+)?(?:required|mandatory|a\s+must)\b"
    r"|\brequires?\s+(?:a\s+|an\s+)?(?:bachelor|master|degree|ph\.?\s?d|bs\b|ms\b)"
    r"|\bmust\s+(?:have|possess|hold)\s+(?:a\s+|an\s+)?(?:bachelor|master|degree)"
    r"|\bminimum\s+(?:of\s+)?(?:a\s+)?(?:bachelor|master)['’]?s?\b",
    re.I,
)

_RELOCATION_NEGATIVE_RE = re.compile(
    r"\bno\s+relocation\b|\brelocation\s+(?:is\s+)?not\s+(?:available|offered|provided)\b", re.I
)
_RELOCATION_POSITIVE_RE = re.compile(
    r"\brelocation\s+(?:assistance|package|support|benefits?|bonus|allowance|stipend|provided|offered|available)\b"
    r"|\b(?:assistance|help|support)\s+with\s+relocat"
    r"|\bwe(?:['’]ll|\s+will)?\s+(?:help\s+you\s+)?relocat"
    r"|\bwilling\s+to\s+relocate\s+you\b",
    re.I,
)

# --- min_years_experience -------------------------------------------------
# A number followed by "year(s)" (optionally the low end of a range: "3-5
# years" -> 3, "3+ years" -> 3). Only counted as a *requirement* when an
# "experience" word follows within a short window, or a "minimum / at least /
# requires" cue precedes it — so "5 years ago" or "a 10-year partnership" in
# prose don't register. `\d{1,2}` caps it below 100 so "our 150 year history"
# can't match.
_YEARS_TOKEN_RE = re.compile(
    r"(?P<lo>\d{1,2})\s*\+?\s*(?:(?:to|-|–|—|or)\s*\d{1,2}\s*)?years?\b", re.I
)
_YEARS_CUE_BEFORE_RE = re.compile(
    r"\b(?:minimum|min\.?|at\s+least|at\s+minimum|require[sd]?|requiring)\b", re.I
)
# "…years [of / relevant / hands-on / professional …] experience" — the word
# "experience" close after the number is the signal this is a requirement and
# not "5 years ago" / "a 3-year contract".
_YEARS_CUE_AFTER_RE = re.compile(r"\bexperience\b", re.I)

# Spoken/human languages a posting can require. Deliberately excludes English
# (a near-universal default, not a differentiator) and anything that collides
# with a programming-language name (Go, Rust, R, Swift…) — those are tech_tags.
_HUMAN_LANGUAGES = {
    "german": "German", "french": "French", "spanish": "Spanish", "italian": "Italian",
    "portuguese": "Portuguese", "dutch": "Dutch", "flemish": "Dutch", "arabic": "Arabic",
    "mandarin": "Mandarin", "cantonese": "Cantonese", "japanese": "Japanese",
    "korean": "Korean", "hindi": "Hindi", "polish": "Polish", "turkish": "Turkish",
    "hebrew": "Hebrew", "russian": "Russian", "ukrainian": "Ukrainian",
    "swedish": "Swedish", "norwegian": "Norwegian", "danish": "Danish",
    "finnish": "Finnish", "greek": "Greek", "czech": "Czech", "slovak": "Slovak",
    "romanian": "Romanian", "bulgarian": "Bulgarian", "hungarian": "Hungarian",
    "croatian": "Croatian", "serbian": "Serbian", "vietnamese": "Vietnamese",
    "thai": "Thai", "indonesian": "Indonesian", "malay": "Malay", "tagalog": "Tagalog",
    "urdu": "Urdu", "bengali": "Bengali", "farsi": "Farsi", "persian": "Farsi",
    "afrikaans": "Afrikaans",
}
_LANGUAGE_CUE_RE = re.compile(
    r"\b(?:fluen\w+|nativ\w+|proficien\w+|business[- ]level|professional\s+working|"
    r"conversational|mother\s?tongue|bilingual|speak\w*|spoken|written|"
    r"command\s+of|knowledge\s+of|language\s+skills?|skills?\s+in|verbal|"
    r"communicat\w+(?:\s+skills?)?\s+in)\b",
    re.I,
)


def _detect_min_years_experience(text):
    best = None
    for m in _YEARS_TOKEN_RE.finditer(text):
        before = text[max(0, m.start() - 45): m.start()]
        after = text[m.end(): m.end() + 30]
        if not (_YEARS_CUE_BEFORE_RE.search(before) or _YEARS_CUE_AFTER_RE.search(after)):
            continue
        try:
            val = int(m.group("lo"))
        except (TypeError, ValueError):
            continue
        if 1 <= val <= 20 and (best is None or val < best):
            best = val
    return best


def _detect_languages_required(text):
    found = []
    for token, canonical in _HUMAN_LANGUAGES.items():
        if canonical in found:
            continue
        for m in re.finditer(r"\b" + token + r"\b", text, re.I):
            window = text[max(0, m.start() - 35): m.end() + 35]
            if _LANGUAGE_CUE_RE.search(window):
                found.append(canonical)
                break
    return sorted(found)


_CURRENCY_CODES = {
    "$": "USD", "US$": "USD", "USD": "USD",
    "€": "EUR", "EUR": "EUR",
    "£": "GBP", "GBP": "GBP",
    "C$": "CAD", "CAD": "CAD",
    "A$": "AUD", "AUD": "AUD",
    "₹": "INR", "INR": "INR",
    "AED": "AED", "SAR": "SAR", "EGP": "EGP",
}
_SALARY_NUM = r"\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d+)?\s?[kK]|\d{1,7}"
_SALARY_RANGE_RE = re.compile(
    r"(?P<cur>US\$|C\$|A\$|\$|€|£|₹|USD|EUR|GBP|CAD|AUD|INR|AED|SAR|EGP)\s?"
    r"(?P<lo>" + _SALARY_NUM + r")"
    r"\s?(?:-|–|—|to)\s?"
    r"(?:US\$|C\$|A\$|\$|€|£|₹|USD|EUR|GBP|CAD|AUD|INR|AED|SAR|EGP)?\s?"
    r"(?P<hi>" + _SALARY_NUM + r")",
    re.I,
)
_SALARY_PER_HOUR_RE = re.compile(r"\bper\s+hour\b|\b/\s?hr\b|\bhourly\b|\ban\s+hour\b", re.I)
_SALARY_PER_MONTH_RE = re.compile(r"\bper\s+month\b|\b/\s?mo\b|\bmonthly\b", re.I)
_SALARY_PER_YEAR_RE = re.compile(
    r"\bper\s+year\b|\bper\s+annum\b|\bannually\b|\bannual\b|\b/\s?yr\b|\bp\.?a\.?\b|\byearly\b", re.I
)


def detect_tech_tags(text):
    """Ordered, de-duplicated list of canonical tech tags explicitly named in
    ``text``. First-match-wins over TECH_TAG_PATTERNS so "React Native" is
    never also reported as bare "React" unless "React" appears separately."""
    if not text:
        return []
    found = []
    seen = set()
    for tag, rx in TECH_TAG_PATTERNS:
        if tag in seen:
            continue
        if rx.search(text):
            found.append(tag)
            seen.add(tag)
    return found


def detect_requirements(text):
    """Work-authorisation / education / relocation / experience facets stated
    in ``text``.

    Returns a dict containing only the keys the text is explicit about:
      ``visa_sponsorship``      True | False   (False only on an explicit "no …")
      ``degree_required``       True | False   (False only on an explicit "no degree")
      ``relocation``            True | False   (False only on an explicit "no relocation")
      ``min_years_experience``  int            (lower bound; only with an "…experience" cue)
      ``languages_required``    [str]          (spoken languages with a fluency cue; never English)
    A silent text yields ``{}``.
    """
    out = {}
    if not text:
        return out
    if _VISA_NEGATIVE_RE.search(text):
        out["visa_sponsorship"] = False
    elif _VISA_POSITIVE_RE.search(text):
        out["visa_sponsorship"] = True

    if _NO_DEGREE_RE.search(text):
        out["degree_required"] = False
    elif _DEGREE_REQUIRED_RE.search(text):
        out["degree_required"] = True

    if _RELOCATION_NEGATIVE_RE.search(text):
        out["relocation"] = False
    elif _RELOCATION_POSITIVE_RE.search(text):
        out["relocation"] = True

    years = _detect_min_years_experience(text)
    if years is not None:
        out["min_years_experience"] = years

    langs = _detect_languages_required(text)
    if langs:
        out["languages_required"] = langs
    return out


def _salary_amount(raw):
    raw = raw.strip().lower().replace(" ", "")
    if raw.endswith("k"):
        return int(round(float(raw[:-1]) * 1000))
    return int(raw.replace(",", ""))


def parse_salary(text):
    """A literal pay range lifted straight from the posting, or None.

    Strict: needs an explicit currency mark and a two-ended range. Rejects
    anything that doesn't look like real pay (min > max, a >10x spread, or
    amounts outside sane annual/hourly bounds) rather than guess. ``period``
    is read from nearby wording when present, otherwise inferred from
    magnitude — that inference is arithmetic on the stated numbers, it does
    not invent the numbers themselves.
    """
    if not text:
        return None
    m = _SALARY_RANGE_RE.search(text)
    if not m:
        return None
    raw_cur = m.group("cur")
    cur = _CURRENCY_CODES.get(raw_cur) or _CURRENCY_CODES.get(raw_cur.upper())
    if cur is None:
        return None
    try:
        lo = _salary_amount(m.group("lo"))
        hi = _salary_amount(m.group("hi"))
    except (ValueError, TypeError):
        return None
    if lo <= 0 or hi <= 0 or lo > hi or hi > lo * 10:
        return None

    window = text[max(0, m.start() - 40): m.end() + 40]
    if _SALARY_PER_HOUR_RE.search(window):
        period = "hour"
    elif _SALARY_PER_MONTH_RE.search(window):
        period = "month"
    elif _SALARY_PER_YEAR_RE.search(window):
        period = "year"
    else:
        period = "hour" if hi < 1000 else ("month" if hi < 10000 else "year")

    bounds = {
        "hour": (5, 500),
        "month": (500, 100_000),
        "year": (10_000, 2_000_000),
    }[period]
    if not (bounds[0] <= lo and hi <= bounds[1]):
        return None
    return {"min": lo, "max": hi, "currency": cur, "period": period}


def extract_job_facets(title, location="", description=""):
    """Merge-ready dict of every facet detectable from the parts of a posting
    we have. Only present keys are returned, so ``record.update(facets)`` is
    always safe. ``tech_tags`` and requirement facets scan the whole blob;
    ``salary`` prefers the description (a title rarely carries a real range).
    """
    blob = " ".join(p for p in (title, location, description) if p)
    facets = {}
    tags = detect_tech_tags(blob)
    if tags:
        facets["tech_tags"] = tags
    facets.update(detect_requirements(blob))
    salary = parse_salary(description) or parse_salary(blob)
    if salary:
        facets["salary"] = salary
    return facets
