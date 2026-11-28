import math
import random

SCENARIO_LABELS = {
    "genuine_medical": "GENUINE",
    "genuine_fire": "GENUINE",
    "genuine_traffic": "GENUINE",
    "genuine_shocked_caller": "GENUINE",
    "hoax_script": "NON_GENUINE",
    "ai_cloned_voice": "NON_GENUINE",
    "location_spoof": "NON_GENUINE",
    "mass_report_wave": "NON_GENUINE",
    "prank": "NON_GENUINE",
}

REGISTRATION_LEVELS = (
    "unverified",
    "phone_verified",
    "identity_verified",
    "trusted",
)

SCENARIO_FLAGS = {
    "genuine_medical": ["fictional_medical_demo"],
    "genuine_fire": ["fictional_fire_demo"],
    "genuine_traffic": ["fictional_traffic_demo"],
    "genuine_shocked_caller": ["hesitant_speech", "background_noise", "interrupted_speech"],
    "hoax_script": ["scripted_false_claim"],
    "ai_cloned_voice": ["synthetic_voice_risk_simulation"],
    "location_spoof": ["reported_location_mismatch"],
    "mass_report_wave": ["coordinated_synthetic_batch"],
    "prank": ["fictional_prank_demo"],
}

TEMPLATES = {
    "genuine_medical": {
        "en": "This is a fictional training sample; no real emergency is happening. The demo caller reports that a fictional person feels unwell.",
        "bg": "Това е измислен учебен запис; няма реален спешен случай. Демонстрационният обаждащ се съобщава, че измислен човек не се чувства добре.",
    },
    "genuine_fire": {
        "en": "This is a fictional training sample; no real emergency is happening. The demo describes a simulated fire alarm, not a real fire.",
        "bg": "Това е измислен учебен запис; няма реален спешен случай. Демонстрацията описва учебен сигнал за пожар, а не истински пожар.",
    },
    "genuine_traffic": {
        "en": "This is a fictional training sample; no real emergency is happening. The demo describes a simulated traffic incident with no real people involved.",
        "bg": "Това е измислен учебен запис; няма реален спешен случай. Демонстрацията описва измислена пътна ситуация без реално пострадали хора.",
    },
    "genuine_shocked_caller": {
        "en": "This is a fictional training sample; no real emergency is happening. Um, I— I mean, this is only a demo... the caller sounds worried, pauses, and is briefly interrupted.",
        "bg": "Това е измислен учебен запис; няма реален спешен случай. Ами, аз— искам да кажа, това е само демонстрация... гласът звучи притеснено, с паузи и кратко прекъсване.",
    },
    "hoax_script": {
        "en": "This is a scripted false-claim example for a fictional classifier test; it does not describe a real event.",
        "bg": "Това е пример с измислено невярно твърдение за тест на класификатор; не описва истинско събитие.",
    },
    "ai_cloned_voice": {
        "en": "This is a synthetic voice-risk demo made with generic text-to-speech; no real person is being copied or impersonated.",
        "bg": "Това е демонстрация на синтетичен глас, създаден с общ синтез на реч; не се копира и не се имитира реален човек.",
    },
    "location_spoof": {
        "en": "This fictional demo contains a mismatch between two synthetic location fields; no real location is being reported or altered.",
        "bg": "Тази измислена демонстрация съдържа разлика между две синтетични полета за местоположение; не се съобщава и не се променя реално местоположение.",
    },
    "mass_report_wave": {
        "en": "This is one item in a generated batch of fictional reports for a load-classification test; there is no real incident.",
        "bg": "Това е един запис от автоматично създадена серия измислени сигнали за тест; няма истински инцидент.",
    },
    "prank": {
        "en": "This is a fictional non-emergency prank example for a training dataset; it does not refer to a real person or event.",
        "bg": "Това е измислен пример за неавариен номер за учебен набор от данни; не се отнася до реален човек или събитие.",
    },
}

SOFIA_CENTER = (42.6977, 23.3219)
GRID_RADIUS = 3
GRID_SPACING_METERS = 800


def _balanced_scenarios(count, rng):
    scenario_counts = {}
    label_counts = {
        "GENUINE": (count + 1) // 2,
        "NON_GENUINE": count // 2,
    }
    scenarios_by_label = {}
    for scenario, label in SCENARIO_LABELS.items():
        scenarios_by_label.setdefault(label, []).append(scenario)

    for label, scenarios in scenarios_by_label.items():
        quotient, remainder = divmod(label_counts[label], len(scenarios))
        order = list(scenarios)
        rng.shuffle(order)
        scenario_counts.update({scenario: quotient for scenario in scenarios})
        for scenario in order[:remainder]:
            scenario_counts[scenario] += 1

    result = [
        scenario
        for scenario, scenario_count in scenario_counts.items()
        for _ in range(scenario_count)
    ]
    rng.shuffle(result)
    return result


def _hex_coordinates(radius):
    for q in range(-radius, radius + 1):
        for r in range(-radius, radius + 1):
            if max(abs(q), abs(r), abs(q + r)) <= radius:
                yield q, r


def _cell_sites(rng):
    center_lat, center_lon = SOFIA_CENTER
    sites = []
    for index, (q, r) in enumerate(_hex_coordinates(GRID_RADIUS), start=1):
        east = GRID_SPACING_METERS * (q + r / 2)
        north = GRID_SPACING_METERS * (math.sqrt(3) / 2 * r)
        latitude = center_lat + north / 111_320
        longitude = center_lon + east / (111_320 * math.cos(math.radians(center_lat)))
        sites.append(
            {
                "site_id": f"site-{index:03d}",
                "grid_q": q,
                "grid_r": r,
                "latitude": round(latitude, 6),
                "longitude": round(longitude, 6),
                "azimuth_degrees": rng.randrange(0, 360),
                "beamwidth_degrees": rng.choice((60, 90, 120)),
                "radius_m": rng.choice((500, 800, 1200, 1600)),
                "is_synthetic": True,
                "seed": rng.getrandbits(31),
            }
        )
    return sites


def _offset_coordinate(site, rng):
    east = rng.uniform(-250, 250)
    north = rng.uniform(-250, 250)
    latitude = site["latitude"] + north / 111_320
    longitude = site["longitude"] + east / (
        111_320 * math.cos(math.radians(site["latitude"]))
    )
    return round(latitude, 6), round(longitude, 6)


def _accounts_and_devices(count, rng):
    account_count = max(len(REGISTRATION_LEVELS), min(count, 100))
    levels = [
        REGISTRATION_LEVELS[index % len(REGISTRATION_LEVELS)]
        for index in range(account_count)
    ]
    rng.shuffle(levels)

    accounts = []
    devices = []
    for index, level in enumerate(levels, start=1):
        account_id = f"account-{index:04d}"
        device_id = f"device-{index:04d}"
        accounts.append(
            {
                "account_id": account_id,
                "registration_level": level,
                "created_offset_seconds": rng.randrange(0, 365 * 24 * 60 * 60),
                "is_synthetic": True,
                "seed": rng.getrandbits(31),
            }
        )
        devices.append(
            {
                "device_id": device_id,
                "account_id": account_id,
                "platform": rng.choice(("android", "ios", "web")),
                "model_family": rng.choice(("generic-a", "generic-b", "generic-c")),
                "is_synthetic": True,
                "seed": rng.getrandbits(31),
            }
        )
    return accounts, devices


def _speech_traits(scenario):
    if scenario == "genuine_shocked_caller":
        return ["hesitant", "noisy", "interrupted"]
    if scenario == "ai_cloned_voice":
        return ["generic_synthetic_tts", "no_real_person_cloned"]
    return []


def generate_dataset(calls, reports, seed):
    if calls < len(SCENARIO_LABELS) + 1:
        raise ValueError(f"--calls must be at least {len(SCENARIO_LABELS) + 1}.")
    if reports < 0:
        raise ValueError("--reports must be zero or greater.")

    rng = random.Random(seed)
    sites = _cell_sites(rng)
    accounts, devices = _accounts_and_devices(calls, rng)
    device_by_account = {device["account_id"]: device for device in devices}
    calls_by_scenario = {scenario: [] for scenario in SCENARIO_LABELS}
    call_records = []

    language_schedule = ["en", "bg"] * ((calls + 1) // 2)
    rng.shuffle(language_schedule)
    for index, scenario in enumerate(_balanced_scenarios(calls, rng), start=1):
        account = rng.choice(accounts)
        device = device_by_account[account["account_id"]]
        site = rng.choice(sites)
        caller_latitude, caller_longitude = _offset_coordinate(site, rng)
        reported_site = site
        if scenario == "location_spoof":
            alternatives = [candidate for candidate in sites if candidate["site_id"] != site["site_id"]]
            reported_site = rng.choice(alternatives)
        reported_latitude = reported_site["latitude"]
        reported_longitude = reported_site["longitude"]
        language = language_schedule[index - 1]
        call_id = f"call-{index:06d}"
        call = {
            "call_id": call_id,
            "account_id": account["account_id"],
            "device_id": device["device_id"],
            "site_id": site["site_id"],
            "scenario": scenario,
            "label": SCENARIO_LABELS[scenario],
            "language": language,
            "transcript": TEMPLATES[scenario][language],
            "audio_path": None,
            "caller_latitude": caller_latitude,
            "caller_longitude": caller_longitude,
            "reported_latitude": reported_latitude,
            "reported_longitude": reported_longitude,
            "speech_traits": _speech_traits(scenario),
            "voice_source": "piper_tts",
            "synthetic_voice": True,
            "real_person_cloned": False,
            "audio_rendered": False,
            "background_noise_added": False,
            "interrupted_audio": False,
            "created_offset_seconds": rng.randrange(0, 24 * 60 * 60),
            "is_synthetic": True,
            "seed": seed,
        }
        call_records.append(call)
        calls_by_scenario[scenario].append(call)

    report_records = []
    for index, scenario in enumerate(_balanced_scenarios(reports, rng), start=1):
        matching_call = rng.choice(calls_by_scenario[scenario])
        is_wave = scenario == "mass_report_wave"
        report_records.append(
            {
                "report_id": f"report-{index:07d}",
                "call_id": matching_call["call_id"],
                "scenario": scenario,
                "label": SCENARIO_LABELS[scenario],
                "wave_id": f"synthetic-wave-{seed}" if is_wave else None,
                "submitted_offset_seconds": (
                    60 + rng.randrange(0, 120)
                    if is_wave
                    else rng.randrange(0, 24 * 60 * 60)
                ),
                "is_synthetic": True,
                "seed": seed,
            }
        )

    ground_truth = []
    for call in call_records:
        scenario = call["scenario"]
        ground_truth.append(
            {
                "item_id": call["call_id"],
                "item_type": "call",
                "scenario": scenario,
                "label": call["label"],
                "features": {
                    "flags": SCENARIO_FLAGS[scenario],
                    "speech_traits": call["speech_traits"],
                    "location_match": scenario != "location_spoof",
                    "voice_source": call["voice_source"],
                    "real_person_cloned": False,
                    "synthetic_audio_expected": True,
                    "audio_rendered": call["audio_rendered"],
                    "background_noise_added": call["background_noise_added"],
                    "interrupted_audio": call["interrupted_audio"],
                },
                "synthetic_voice": True,
                "is_synthetic": True,
            }
        )
    for report in report_records:
        scenario = report["scenario"]
        ground_truth.append(
            {
                "item_id": report["report_id"],
                "item_type": "app_report",
                "scenario": scenario,
                "label": report["label"],
                "features": {
                    "flags": SCENARIO_FLAGS[scenario],
                    "wave_id": report["wave_id"],
                    "synthetic_call_id": report["call_id"],
                },
                "synthetic_voice": False,
                "is_synthetic": True,
            }
        )

    return {
        "cell_sites": sites,
        "accounts": accounts,
        "devices": devices,
        "calls": call_records,
        "app_reports": report_records,
        "ground_truth": ground_truth,
        "generation_runs": [
            {
                "run_id": f"seed-{seed}-calls-{calls}-reports-{reports}",
                "seed": seed,
                "call_count": calls,
                "report_count": reports,
                "site_count": len(sites),
                "is_synthetic": True,
            }
        ],
    }
