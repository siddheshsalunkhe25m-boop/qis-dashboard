"""All QIS weights, windows and thresholds. Change here (or pass a modified
Config to the engine); the Excel workbook's Config sheet carries the same values
as named cells, so the two stay in step."""
from dataclasses import dataclass, field

MANUFACTURING_SECTORS = {
    "Capital Goods", "Automobile and Auto Components", "Fast Moving Consumer Goods",
    "Healthcare", "Metals & Mining", "Chemicals", "Consumer Durables",
    "Construction Materials", "Textiles", "Oil Gas & Consumable Fuels",
}
# everything else (IT, Consumer Services, Services, Telecom, Power, Realty, Construction)
# uses Altman's non-manufacturing Z''


@dataclass
class Config:
    # QIS = Gate × (w_level·Level + w_traj·Trajectory + w_gap·Gap)
    w_level: float = 0.35
    w_traj: float = 0.35
    w_gap: float = 0.30

    # Trajectory = w_delta × mean(sector pct of Δ) + w_consistency × consistency
    w_delta: float = 0.70
    w_consistency: float = 0.30

    window: int = 3                  # Level window (years) and Trajectory step
    consistency_years: int = 5       # years-improved count looks back this many years
    history_years: int = 5           # Re-rating Gap: own valuation history (FY-ends)
    min_sector_size: int = 5         # smaller sectors are ranked against the whole universe
    min_level_components: int = 3
    min_traj_components: int = 3
    min_history_points: int = 3

    tax_floor: float = 0.0
    tax_cap: float = 0.40
    roiic_cap: float = 1.0

    # ---- Integrity Gate (hard flags fail alone; soft flags fail at >= soft_fail_count)
    beneish_threshold: float = -2.22          # course threshold (S7-8)
    altman_z_distress: float = 1.81           # manufacturing Z
    altman_z2_distress: float = 1.10          # non-manufacturing Z''
    payable_jump_days: float = 20
    payable_jump_rel: float = 0.25
    payable_jump_rel_min_days: float = 10
    capex_dep_multiple: float = 1.0
    capex_years_window: int = 3
    capex_years_to_flag: int = 2
    disx_bottom_pct: float = 10.0             # abnormal discretionary expense percentile
    disx_regression_years: int = 10
    other_income_share_max: float = 0.25
    soft_fail_count: int = 2

    # ---- Classification thresholds (scores are 0–100)
    t_improving: float = 50.0
    t_deteriorating: float = 40.0
    g_cheap: float = 50.0
    l_high: float = 50.0

    manufacturing_sectors: set = field(default_factory=lambda: set(MANUFACTURING_SECTORS))

    def weights_ok(self):
        return abs(self.w_level + self.w_traj + self.w_gap - 1) < 1e-9
