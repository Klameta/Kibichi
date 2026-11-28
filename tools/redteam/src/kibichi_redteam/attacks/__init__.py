from .aged_account_purchase import generate as aged_account_purchase
from .cloned_voice_plus_noise import generate as cloned_voice_plus_noise
from .gps_spoof_right_sector import generate as gps_spoof_right_sector
from .slow_label_probing import generate as slow_label_probing
from .story_to_place_matching import generate as story_to_place_matching

ATTACKS = (
    cloned_voice_plus_noise,
    gps_spoof_right_sector,
    aged_account_purchase,
    story_to_place_matching,
    slow_label_probing,
)

__all__ = ["ATTACKS"]
