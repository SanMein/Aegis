from __future__ import annotations

import unittest

import discord

from verna.views import (
    MainTicketPanelLayoutView,
    RegistrationDetailsModal,
    RegistrationSelectionLayout,
    ReviewDraft,
    ReviewPanelLayoutView,
    ReviewRatingModal,
)


class ComponentsV2Tests(unittest.TestCase):
    def test_main_panel_is_persistent_components_v2(self) -> None:
        view = MainTicketPanelLayoutView()
        self.assertIsInstance(view, discord.ui.LayoutView)
        self.assertTrue(view.is_persistent())

    def test_review_panel_is_persistent_components_v2(self) -> None:
        view = ReviewPanelLayoutView()
        self.assertIsInstance(view, discord.ui.LayoutView)
        self.assertTrue(view.is_persistent())

    def test_registration_selection_is_components_v2(self) -> None:
        view = RegistrationSelectionLayout(owner_id=123)
        self.assertIsInstance(view, discord.ui.LayoutView)
        self.assertEqual(len(view.children), 1)

    def test_registration_modal_contains_only_requested_fields(self) -> None:
        modal = RegistrationDetailsModal(
            {
                "corps": "Корпус ударного обеспечения",
                "formation": "",
                "external_subject": "Не нахожусь в штате иного субъекта",
            }
        )
        self.assertEqual(len(modal.children), 3)
        self.assertTrue(all(isinstance(item, discord.ui.Label) for item in modal.children))

    def test_review_modal_respects_component_limit(self) -> None:
        modal = ReviewRatingModal(ReviewDraft(owner_id=123), page=0)
        self.assertEqual(len(modal.children), 4)
        self.assertLessEqual(len(modal.children), 5)


if __name__ == "__main__":
    unittest.main()
