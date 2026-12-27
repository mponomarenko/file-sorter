"""Shared acceptance cases for classifier modes (chat, logprob, systemone).

Each case describes one file and the acceptable outcome after category
normalization, so cases compare CategoryPath values, not model strings.

Note on logprob: that mode classifies in two passes (top-level group, then
subcategories inside the winning group), so a case's acceptable set must
include every leaf under the groups the model may legitimately pick.
"""

from dataclasses import dataclass


@dataclass
class AcceptanceCase:
    name: str
    filename: str
    mime: str
    sample: str
    # Exact normalized category path this case must produce.
    expect: str | None = None
    # Alternative acceptable normalized paths (reasonable ties).
    acceptable: tuple[str, ...] = ()
    # True when the case only requires a valid, non-unknown outcome.
    not_unknown: bool = False
    notes: str = ""


# Cases where the expected mapping is unambiguous given file name, path and
# content sample. Kept deliberately small: the acceptance suite checks that
# every mode reaches the right answer on obvious cases, not full precision.
ACCEPTANCE_CASES: tuple[AcceptanceCase, ...] = (
    AcceptanceCase(
        name="invoice_pdf",
        filename="invoice_2024.pdf",
        mime="application/pdf",
        sample="Tax invoice for consulting services. Amount due: $1,200.",
        expect="Documents/Finance",
        notes="Billing documents classify as finance.",
    ),
    AcceptanceCase(
        name="vacation_photo_jpg",
        filename="IMG_2024_vacation.jpg",
        mime="image/jpeg",
        sample="",
        expect="Media/Photos",
        notes="Photo files map to the photos category.",
    ),
    AcceptanceCase(
        name="song_mp3",
        filename="favorite_song.mp3",
        mime="audio/mpeg",
        sample="",
        expect="Media/Music",
        notes="Audio content maps to music.",
    ),
    AcceptanceCase(
        name="python_source",
        filename="main.py",
        mime="text/x-python",
        sample="def main():\n    print('hello')\n",
        expect="Software/Source_Code",
        notes="Code files map to source code.",
    ),
    AcceptanceCase(
        name="installer_exe",
        filename="setup_installer.exe",
        mime="application/x-msdownload",
        sample="",
        expect="Software/Installers",
        notes="Executables map to installers.",
    ),
    AcceptanceCase(
        name="movie_mp4",
        filename="home_video.mp4",
        mime="video/mp4",
        sample="",
        expect="Media/Videos",
        # The shared tree has Videos as a leaf with Movies/Shows templates,
        # while other category configs may expose Clips as the general bucket.
        acceptable=("Media/Clips",),
        notes="Videos map to videos; clips is a reasonable alternative.",
    ),
    AcceptanceCase(
        name="research_paper",
        filename="attention_is_all_you_need.pdf",
        mime="application/pdf",
        sample="We propose a new network architecture based on attention mechanisms.",
        expect="Media/Books/Research",
        # Media/Books is the parent when a mode cannot offer the leaf; the
        # exact leaf only exists in some category configs/models.
        acceptable=("Documents/Other", "Media/Books"),
        notes="Research papers may land in documents or the books parent.",
    ),
)


def case_outcome(case: AcceptanceCase, path_str: str) -> str:
    """'pass' | 'fail' | 'unknown' for one acceptance case result."""
    if path_str in ("Unknown", "Unknown/"):
        return "unknown"
    if case.expect and path_str == case.expect:
        return "pass"
    if case.acceptable and path_str in case.acceptable:
        return "pass"
    if case.not_unknown:
        return "pass"
    return "fail"
