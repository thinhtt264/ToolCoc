"""Campaign entry point for the shared session ticket."""

from pathlib import Path

from gametool.desktop.ticket import REPORT_RETENTION_S, SessionReport

__all__ = ["REPORT_RETENTION_S", "CampaignReport"]


class CampaignReport(SessionReport):
    def __init__(self, output: Path):
        super().__init__(output, "Chiến dịch")
