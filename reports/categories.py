"""Universal category metadata, subcategory suggestions, guidance, and privacy flags."""

from reports.models import Report

SENSITIVE_CATEGORIES = frozenset(
    {
        Report.Category.DOCUMENTS,
        Report.Category.PAYMENT_CARDS,
    }
)

# Automatic external-AI image extraction is explicitly disabled for sensitive categories.
EXTERNAL_AI_EXTRACTION_ENABLED_BY_CATEGORY = {
    choice: (choice not in SENSITIVE_CATEGORIES) for choice, _ in Report.Category.choices
}

CATEGORY_SUBCATEGORY_SUGGESTIONS: dict[str, list[str]] = {
    Report.Category.BAGS: [
        "Backpack",
        "Handbag",
        "School Bag",
        "Laptop Bag",
        "Suitcase",
        "Travel Bag",
    ],
    Report.Category.WALLETS: [
        "Wallet",
        "Purse",
        "Card Holder",
        "Coin Purse",
    ],
    Report.Category.DOCUMENTS: [
        "Passport",
        "Identity Card",
        "Student ID",
        "Driving Licence",
        "Certificate",
        "Notebook",
    ],
    Report.Category.PAYMENT_CARDS: [
        "Debit Card",
        "Credit Card",
        "ATM Card",
        "Student Card",
        "Access Card",
    ],
    Report.Category.CASH: [
        "Banknotes",
        "Coins",
        "Cash Envelope",
    ],
    Report.Category.JEWELRY: [
        "Ring",
        "Necklace",
        "Bracelet",
        "Earrings",
        "Pendant",
        "Chain",
        "Bangle",
        "Anklet",
    ],
    Report.Category.WATCHES: [
        "Wristwatch",
        "Smartwatch",
        "Watch Strap",
    ],
    Report.Category.ELECTRONICS: [
        "Smartphone",
        "Laptop",
        "Tablet",
        "Headphones",
        "Earbuds",
        "Charger",
        "Power Bank",
    ],
    Report.Category.CLOTHING: [
        "Shirt",
        "Jacket",
        "Coat",
        "Sweater",
        "Uniform",
        "Scarf",
    ],
    Report.Category.FOOTWEAR: [
        "Shoes",
        "Sneakers",
        "Sandals",
        "Slippers",
        "Boots",
    ],
    Report.Category.KEYS: [
        "House Keys",
        "Car Keys",
        "Bike Keys",
        "Keychain",
    ],
    Report.Category.BOOKS: [
        "Textbook",
        "Novel",
        "Notebook",
        "Journal",
    ],
    Report.Category.STATIONERY: [
        "Pen",
        "Pencil",
        "Calculator",
        "Geometry Box",
    ],
    Report.Category.EYEWEAR: [
        "Prescription Glasses",
        "Sunglasses",
        "Eyeglasses Case",
    ],
    Report.Category.ACCESSORIES: [
        "Belt",
        "Umbrella",
        "Bag Charm",
        "Hair Accessory",
    ],
    Report.Category.SPORTS_EQUIPMENT: [
        "Football",
        "Cricket Bat",
        "Racket",
        "Sports Kit",
    ],
    Report.Category.MUSICAL_INSTRUMENTS: [
        "Guitar",
        "Keyboard",
        "Flute",
        "Accessories",
    ],
    Report.Category.TOOLS: [
        "Screwdriver",
        "Tool Kit",
        "Measuring Equipment",
    ],
    Report.Category.HOUSEHOLD_ITEMS: [
        "Bottle",
        "Lunch Box",
        "Container",
        "Blanket",
    ],
    Report.Category.TOYS: [
        "Toy",
        "Figurine",
        "Collectible",
        "Board Game",
    ],
    Report.Category.MEDICAL_AIDS: [
        "Walking Stick",
        "Mobility Aid",
        "Hearing Aid",
    ],
    Report.Category.OTHER: [],
}

CATEGORY_GUIDANCE: dict[str, dict] = {
    Report.Category.BAGS: {
        "hints": [
            "Bag type (backpack, handbag, suitcase, laptop bag)",
            "Brand, color, material, and approximate size",
            "Number/type of compartments and distinctive patterns or tags",
        ],
        "title_placeholder": "e.g., Navy Canvas Laptop Backpack",
        "brand_placeholder": "e.g., Samsonite, Nike, JanSport",
        "material_placeholder": "e.g., Nylon, Canvas, Leather",
        "sensitive_warning": "",
    },
    Report.Category.WALLETS: {
        "hints": [
            "Wallet or purse type, color, material, and brand",
            "Distinctive stitching, clasp, or design",
            "General non-sensitive contents description (never enter card or ID numbers)",
        ],
        "title_placeholder": "e.g., Brown Leather Bi-Fold Wallet",
        "brand_placeholder": "e.g., Fossil, Coach, Generic",
        "material_placeholder": "e.g., Leather, Faux Leather, Fabric",
        "sensitive_warning": "Privacy notice: Do not enter payment card numbers, PINs, or national ID numbers in the description.",
    },
    Report.Category.DOCUMENTS: {
        "hints": [
            "Document type and issuing organization (e.g., University Registrar)",
            "General appearance, cover/folder color, and non-sensitive marks",
            "Never enter full passport numbers, national ID numbers, or sensitive codes",
        ],
        "title_placeholder": "e.g., University Student ID Card in Blue Holder",
        "brand_placeholder": "e.g., University Registrar, Passport Office",
        "material_placeholder": "e.g., Laminated Card, Paper Booklet, Plastic Sleeve",
        "sensitive_warning": (
            "Sensitive Document Warning: Cover or blur complete identity/passport numbers before uploading any photo, "
            "and never type full government ID numbers. External AI photo extraction is disabled for Documents."
        ),
    },
    Report.Category.PAYMENT_CARDS: {
        "hints": [
            "Card type (debit, credit, access, student card) and issuing bank/organization",
            "General card color, artwork, or card sleeve",
            "Never enter full card numbers, CVV, PINs, expiry dates, or credentials",
        ],
        "title_placeholder": "e.g., Blue Bank Debit Card in Clear Sleeve",
        "brand_placeholder": "e.g., HBL, Visa, MasterCard, University Bank",
        "material_placeholder": "e.g., PVC Plastic, Metal",
        "sensitive_warning": (
            "Sensitive Payment Card Warning: Never upload photos showing full card numbers or CVV, "
            "and never enter card numbers, PINs, or expiry dates. Cover or blur sensitive digits first. "
            "External AI photo extraction is disabled for Payment Cards."
        ),
    },
    Report.Category.CASH: {
        "hints": [
            "Currency and general denomination notes or coins",
            "Approximate quantity or whether it was inside an envelope, pouch, or clip",
            "You do not need to disclose exact cash amounts publicly",
        ],
        "title_placeholder": "e.g., White Paper Envelope Containing Currency Notes",
        "brand_placeholder": "e.g., Currency type (PKR, USD, EUR)",
        "material_placeholder": "e.g., Paper Envelope, Rubber Band, Coin Pouch",
        "sensitive_warning": "",
    },
    Report.Category.JEWELRY: {
        "hints": [
            "Item type (ring, necklace, bracelet, pendant, bangle, anklet)",
            "Material appearance (if known), color, stone/decorative details, approximate size",
            "Engravings or distinctive clasps (note: material claims are user-reported only)",
        ],
        "title_placeholder": "e.g., Silver-Colored Band Ring with Blue Stone",
        "brand_placeholder": "e.g., Maker or Jeweler mark (if visible)",
        "material_placeholder": "e.g., Silver-toned metal, Gold-plated, Beaded",
        "sensitive_warning": "",
    },
    Report.Category.WATCHES: {
        "hints": [
            "Watch style (analog, digital, smartwatch) and brand/model",
            "Strap material, dial color, and bezel or clasp scratches",
        ],
        "title_placeholder": "e.g., Silver Casio Analog Wristwatch",
        "brand_placeholder": "e.g., Casio, Seiko, Apple Watch",
        "material_placeholder": "e.g., Stainless Steel, Silicone, Leather",
        "sensitive_warning": "",
    },
    Report.Category.ELECTRONICS: {
        "hints": [
            "Device type, brand, model, color, and included accessories/cases",
            "Distinctive marks, stickers, or screen cracks (avoid unnecessary serial/IMEI numbers)",
        ],
        "title_placeholder": "e.g., Black Samsung Galaxy S23 Smartphone",
        "brand_placeholder": "e.g., Samsung, Apple, Dell, Sony",
        "material_placeholder": "e.g., Aluminum, Glass, Matte Plastic",
        "sensitive_warning": "",
    },
    Report.Category.CLOTHING: {
        "hints": [
            "Garment type, brand/label, color, fabric material, and approximate size",
            "Logos, patches, zippers, or stains",
        ],
        "title_placeholder": "e.g., Dark Green Hooded Winter Jacket",
        "brand_placeholder": "e.g., Zara, Uniqlo, University Hoodie",
        "material_placeholder": "e.g., Cotton, Wool, Polyester Fleece",
        "sensitive_warning": "",
    },
    Report.Category.FOOTWEAR: {
        "hints": [
            "Footwear type, brand, color, material, and size (single shoe or pair)",
            "Sole pattern, lace color, or wear marks",
        ],
        "title_placeholder": "e.g., White Running Sneakers Pair",
        "brand_placeholder": "e.g., Adidas, Nike, Bata",
        "material_placeholder": "e.g., Mesh, Leather, Rubber",
        "sensitive_warning": "",
    },
    Report.Category.KEYS: {
        "hints": [
            "Key type (house, car, bike, locker), approximate number of keys",
            "Keychain charm, tag color, or remote fob brand",
        ],
        "title_placeholder": "e.g., Set of 3 Brass Keys on Red Lanyard",
        "brand_placeholder": "e.g., Toyota, Yale, Honda",
        "material_placeholder": "e.g., Brass, Steel, Plastic Tag",
        "sensitive_warning": "",
    },
    Report.Category.BOOKS: {
        "hints": [
            "Book title, author or subject, cover color, and edition",
            "Handwritten name inside cover, bookmarks, or sticky notes",
        ],
        "title_placeholder": "e.g., Linear Algebra Hardcover Textbook",
        "brand_placeholder": "e.g., Pearson, Oxford Press, Author Name",
        "material_placeholder": "e.g., Hardcover, Paperback, Spiral Bound",
        "sensitive_warning": "",
    },
    Report.Category.STATIONERY: {
        "hints": [
            "Item type (calculator, pen, geometry box), brand/model, and color",
            "Stickers, initials, or pouch details",
        ],
        "title_placeholder": "e.g., Black Casio Scientific Calculator",
        "brand_placeholder": "e.g., Casio, Parker, Faber-Castell",
        "material_placeholder": "e.g., Plastic, Metal",
        "sensitive_warning": "",
    },
    Report.Category.EYEWEAR: {
        "hints": [
            "Glasses type (prescription, sunglasses, case), frame shape, and color",
            "Brand logo on temple or case material",
        ],
        "title_placeholder": "e.g., Tortoiseshell Frame Prescription Glasses",
        "brand_placeholder": "e.g., Ray-Ban, Oakley",
        "material_placeholder": "e.g., Acetate, Metal, Hard Case",
        "sensitive_warning": "",
    },
    Report.Category.ACCESSORIES: {
        "hints": [
            "Accessory type (umbrella, belt, hair clip, bag charm), color, and pattern",
            "Distinctive buckle, handle, or fabric",
        ],
        "title_placeholder": "e.g., Compact Black Folding Umbrella",
        "brand_placeholder": "e.g., Brand or maker",
        "material_placeholder": "e.g., Polyester, Leather, Metal",
        "sensitive_warning": "",
    },
    Report.Category.SPORTS_EQUIPMENT: {
        "hints": [
            "Equipment type (football, cricket bat, badminton racket, kit bag)",
            "Brand, color, grip tape, or club decals",
        ],
        "title_placeholder": "e.g., Yonex Badminton Racket in Black Cover",
        "brand_placeholder": "e.g., Yonex, Adidas, CA",
        "material_placeholder": "e.g., Carbon Fiber, Wood, Synthetic",
        "sensitive_warning": "",
    },
    Report.Category.MUSICAL_INSTRUMENTS: {
        "hints": [
            "Instrument or accessory type, brand/model, finish color, and case",
            "Stickers, strap, or tuning peg markings",
        ],
        "title_placeholder": "e.g., Acoustic Guitar in Padded Black Gig Bag",
        "brand_placeholder": "e.g., Yamaha, Fender, Casio",
        "material_placeholder": "e.g., Spruce Wood, Plastic, Metal",
        "sensitive_warning": "",
    },
    Report.Category.TOOLS: {
        "hints": [
            "Tool or equipment type, brand, handle color, and case/pouch",
            "Owner initials or wear marks",
        ],
        "title_placeholder": "e.g., Precision Screwdriver Kit in Gray Case",
        "brand_placeholder": "e.g., Bosch, Stanley, Makita",
        "material_placeholder": "e.g., Chrome Steel, Rubber Grip",
        "sensitive_warning": "",
    },
    Report.Category.HOUSEHOLD_ITEMS: {
        "hints": [
            "Item type (water bottle, lunch box, thermos, blanket), brand, and color",
            "Stickers, dents, or lid color",
        ],
        "title_placeholder": "e.g., Blue Insulated Stainless Steel Water Bottle",
        "brand_placeholder": "e.g., Hydro Flask, Thermos, Tupperware",
        "material_placeholder": "e.g., Stainless Steel, BPA-Free Plastic, Fleece",
        "sensitive_warning": "",
    },
    Report.Category.TOYS: {
        "hints": [
            "Toy, collectible, or game type, character/edition, and color",
            "Missing pieces, packaging, or markings",
        ],
        "title_placeholder": "e.g., Plush Bear Keychain Toy",
        "brand_placeholder": "e.g., Lego, Hasbro, Mattel",
        "material_placeholder": "e.g., Plush Fabric, Plastic, Cardboard",
        "sensitive_warning": "",
    },
    Report.Category.MEDICAL_AIDS: {
        "hints": [
            "Mobility or medical accessory type, brand/model, and color",
            "Handle grip, pouch, or non-sensitive identification tags",
        ],
        "title_placeholder": "e.g., Foldable Aluminum Walking Cane",
        "brand_placeholder": "e.g., Manufacturer or clinic label",
        "material_placeholder": "e.g., Aluminum, Silicone, Hard Case",
        "sensitive_warning": "Privacy notice: Avoid posting private medical diagnosis details or patient ID numbers.",
    },
    Report.Category.OTHER: {
        "hints": [
            "Enter a clear custom category and specific item type",
            "Describe color, material, dimensions, and distinctive features",
        ],
        "title_placeholder": "e.g., Portable Folding Tripod Stand",
        "brand_placeholder": "e.g., Brand / Manufacturer / Issuer (optional)",
        "material_placeholder": "e.g., Metal, Plastic, Fabric (optional)",
        "sensitive_warning": "",
    },
}
