# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the manager names one graphics card of a machine, also beside another of the same name (#893)."""

from .card_keys import is_pci_card_key


def stored_names(worker):
    """``{key: name}`` of the cards the machine reported last; a card without a name has ``None``."""
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    cards = status.get('cards')
    return {card.get('key'): card.get('name') or None
            for card in (cards if isinstance(cards, list) else ()) if isinstance(card, dict)}


def has_twin(names, key):
    """True when another card of ``names`` has the name of the card ``key``."""
    name = names.get(key)
    return name is not None and list(names.values()).count(name) > 1


def label(key, name, twin):
    """``name``, for a card with a twin as ``name (PCI 02:00.0)``, the way the pages say it."""
    if not (name and twin and is_pci_card_key(key)):
        return name
    return f"{name} (PCI {key.split(':', 2)[2]})"
