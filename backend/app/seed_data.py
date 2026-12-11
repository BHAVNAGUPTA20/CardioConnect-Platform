"""Draft diet template content.

STATUS: DRAFT. Generic, non-numeric patient-education text prepared for software
development. It must be reviewed, corrected and approved by the cardiac surgery
team and a clinical dietitian before any patient sees it. The API enforces this:
drafts cannot be added to a patient's plan until a clinician other than the author
approves them. No numeric limits (salt, fluid, potassium) appear here on purpose;
those are entered per patient by the clinician.
"""

SOURCE_NOTE = (
    "DRAFT generic text prepared for development. Requires review by the cardiac surgery team "
    "and a clinical dietitian, and approval in CardioConnect, before use."
)

DRAFT_TEMPLATES = [
    {
        "key": "general_early_recovery",
        "title": "Eating well in the first weeks after heart surgery",
        "procedures": [],
        "phase": "early",
        "condition": "general",
        "content": {
            "en": [
                {
                    "heading": "Meals",
                    "points": [
                        "Eat small meals more often if your appetite is low.",
                        "Include protein at most meals (dal, curd, paneer, eggs, fish or chicken if you eat them) to help healing.",
                        "Eat fresh fruits and vegetables every day, unless your doctor has asked you to limit some of them.",
                    ],
                },
                {
                    "heading": "Fluids",
                    "points": [
                        "Drink the amount of fluid your clinic has advised. Some patients have a fluid limit; it will be shown on this screen if you have one.",
                    ],
                },
                {
                    "heading": "Avoid",
                    "points": [
                        "Do not drink alcohol or use tobacco in any form.",
                        "Do not start herbal medicines, supplements or home remedies without asking your clinic.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "भोजन",
                    "points": [
                        "भूख कम लगे तो थोड़ा-थोड़ा, कई बार खाएँ।",
                        "ज़्यादातर भोजन में प्रोटीन लें (दाल, दही, पनीर, अंडा, या मछली/चिकन अगर आप खाते हैं) ताकि घाव जल्दी भरे।",
                        "रोज़ ताज़े फल और सब्ज़ियाँ खाएँ, जब तक आपके डॉक्टर ने किसी को कम करने के लिए न कहा हो।",
                    ],
                },
                {
                    "heading": "पानी और तरल",
                    "points": [
                        "उतना ही तरल लें जितना आपके क्लिनिक ने बताया है। कुछ मरीज़ों के लिए तरल की सीमा होती है; अगर आपकी है तो वह इसी स्क्रीन पर दिखेगी।",
                    ],
                },
                {
                    "heading": "इनसे बचें",
                    "points": [
                        "शराब और किसी भी रूप में तंबाकू का सेवन न करें।",
                        "क्लिनिक से पूछे बिना कोई जड़ी-बूटी, सप्लीमेंट या घरेलू नुस्खा शुरू न करें।",
                    ],
                },
            ],
        },
    },
    {
        "key": "anticoagulation_food",
        "title": "Food and your blood thinner (warfarin / acenocoumarol)",
        "procedures": [],
        "phase": "any",
        "condition": "anticoagulation",
        "content": {
            "en": [
                {
                    "heading": "Keep your diet steady",
                    "points": [
                        "Green leafy vegetables (palak, methi, sarson, bathua) affect how your blood thinner works.",
                        "You do not need to stop eating them. Eat about the same amount each week, and avoid sudden large changes.",
                        "Tell your clinic if your diet changes a lot (fasting, illness, travel, festival foods).",
                    ],
                },
                {
                    "heading": "Check before you take",
                    "points": [
                        "Ask your clinic before starting any new medicine, herbal product, supplement or home remedy.",
                        "Avoid alcohol.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "खान-पान एक जैसा रखें",
                    "points": [
                        "हरी पत्तेदार सब्ज़ियाँ (पालक, मेथी, सरसों, बथुआ) आपकी खून पतला करने की दवा के असर को बदलती हैं।",
                        "इन्हें बंद करने की ज़रूरत नहीं है। हर हफ़्ते लगभग एक जैसी मात्रा में खाएँ और अचानक बड़ा बदलाव न करें।",
                        "अगर आपका खाना बहुत बदल जाए (व्रत, बीमारी, यात्रा, त्योहार का खाना) तो क्लिनिक को बताएँ।",
                    ],
                },
                {
                    "heading": "लेने से पहले पूछें",
                    "points": [
                        "कोई नई दवा, जड़ी-बूटी, सप्लीमेंट या घरेलू नुस्खा शुरू करने से पहले क्लिनिक से पूछें।",
                        "शराब से बचें।",
                    ],
                },
            ],
        },
    },
    {
        "key": "salt_awareness",
        "title": "Salt: where it hides",
        "procedures": [],
        "phase": "any",
        "condition": "salt_restriction",
        "content": {
            "en": [
                {
                    "heading": "Hidden salt",
                    "points": [
                        "Pickles, papad, namkeen, chips, instant noodles, sauces and packaged foods contain a lot of salt.",
                        "Do not add extra salt at the table.",
                        "Follow the salt advice your clinic has written in your plan.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "छुपा हुआ नमक",
                    "points": [
                        "अचार, पापड़, नमकीन, चिप्स, इंस्टेंट नूडल्स, सॉस और पैकेट वाले खाने में बहुत नमक होता है।",
                        "खाने की मेज़ पर ऊपर से नमक न डालें।",
                        "आपके क्लिनिक ने आपकी योजना में नमक के बारे में जो लिखा है, उसका पालन करें।",
                    ],
                },
            ],
        },
    },
    {
        "key": "heart_healthy_long_term",
        "title": "Heart-healthy eating for the long term",
        "procedures": ["cabg", "combinedValveCabg"],
        "phase": "long_term",
        "condition": "general",
        "content": {
            "en": [
                {
                    "heading": "Everyday choices",
                    "points": [
                        "Prefer whole grains (atta with bran, millets such as mandua/ragi and jhangora) over refined flour.",
                        "Limit deep-fried foods, vanaspati and sweets.",
                        "Keep taking the medicines your doctor prescribed; diet works alongside them, not instead of them.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "रोज़ के फ़ैसले",
                    "points": [
                        "मैदे की जगह साबुत अनाज (चोकर वाला आटा, मंडुआ/रागी, झंगोरा जैसे मोटे अनाज) चुनें।",
                        "तली-भुनी चीज़ें, वनस्पति घी और मिठाइयाँ कम करें।",
                        "डॉक्टर की लिखी दवाइयाँ लेते रहें; खान-पान दवा के साथ काम करता है, उसकी जगह नहीं।",
                    ],
                },
            ],
        },
    },
    {
        "key": "diabetes_after_surgery",
        "title": "Diabetes and eating after surgery",
        "procedures": [],
        "phase": "any",
        "condition": "diabetes",
        "content": {
            "en": [
                {
                    "heading": "Blood sugar",
                    "points": [
                        "Eat at regular times and do not skip meals if you take diabetes medicines or insulin.",
                        "Avoid sugary drinks and sweets.",
                        "Check your sugar as your clinic has advised and record it in Home Monitoring.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "ब्लड शुगर",
                    "points": [
                        "अगर आप शुगर की दवा या इंसुलिन लेते हैं तो समय पर खाएँ और खाना न छोड़ें।",
                        "मीठे पेय और मिठाइयों से बचें।",
                        "क्लिनिक की सलाह के अनुसार शुगर जाँचें और होम मॉनिटरिंग में दर्ज करें।",
                    ],
                },
            ],
        },
    },
    {
        "key": "renal_individual",
        "title": "Kidney disease: individual advice",
        "procedures": [],
        "phase": "any",
        "condition": "renal",
        "content": {
            "en": [
                {
                    "heading": "Your kidneys",
                    "points": [
                        "People with kidney disease often need individual limits (for example on potassium, phosphorus, protein or fluid).",
                        "Follow only the limits your clinic has written in your plan. Do not follow general diet advice that conflicts with them.",
                    ],
                },
            ],
            "hi": [
                {
                    "heading": "आपके गुर्दे",
                    "points": [
                        "गुर्दे की बीमारी वाले लोगों को अक्सर अलग-अलग सीमाएँ चाहिए होती हैं (जैसे पोटैशियम, फ़ॉस्फ़ोरस, प्रोटीन या तरल)।",
                        "केवल वही सीमाएँ मानें जो आपके क्लिनिक ने आपकी योजना में लिखी हैं। उनसे अलग आम सलाह न मानें।",
                    ],
                },
            ],
        },
    },
]
