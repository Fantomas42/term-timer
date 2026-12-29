"""
What the capture of the gyroscope asks for, one cue after the other.

It is spoken to a human, once: every cue is a plain sentence, in French like
the whole session, the notation coming second.
"""
from collections.abc import Iterator
from typing import Final
from typing import NamedTuple

from benchmarks.gyroscope_geometry import held_after

HOME: Final = 'DF'

COLOURS: Final[dict[str, str]] = {
    'U': 'blanc', 'D': 'jaune', 'F': 'vert',
    'B': 'bleu', 'R': 'rouge', 'L': 'orange',
}

# Seconds left to read a cue, and a long one
READ: Final = 4.0
READ_LONG: Final = 7.0


class Cue(NamedTuple):
    """
    Something to do with the cube.

    Its kind is `turn` for an algorithm, `still` for nothing at all during
    some seconds, `place` for a cube put down and taken back, whose way is
    free, and `solve`.
    """

    id: str
    say: str
    algorithm: str = ''
    kind: str = 'turn'
    pace: str = ''
    start: str = HOME
    long: bool = False
    # Seconds of a `still`
    seconds: float = 0.0
    # Most degrees a `still` may move by, fewest ones of a `place`
    angle: float = 0.0
    # Whether who holds it turns too: nothing tells where the front is
    front_free: bool = False
    # Kept to check a detector, never to tune it
    reserved: bool = False

    @property
    def end(self) -> str:
        """How the cube is held when it is over."""
        return held_after(self.algorithm, self.start)

    @property
    def reading(self) -> float:
        """Seconds left to read it."""
        return READ_LONG if self.long or self.start != HOME else READ


class Block(NamedTuple):
    """Some cues of the same kind, a pause coming before them."""

    id: str
    name: str
    minutes: int
    advice: str
    cues: tuple[Cue, ...]


ROTATIONS: Final[dict[str, str]] = {
    'x': "Bascule tout le cube vers l'arrière : la face avant monte dessus",
    "x'": 'Bascule tout le cube vers toi : la face du dessus vient devant',
    'y': "Tourne tout le cube d'un quart de tour vers la gauche",
    "y'": "Tourne tout le cube d'un quart de tour vers la droite",
    'z': "Penche tout le cube d'un quart de tour sur la droite",
    "z'": "Penche tout le cube d'un quart de tour sur la gauche",
}

PACES: Final[dict[str, str]] = {
    'slow': 'lentement, en 2 ou 3 secondes',
    'normal': 'à vitesse normale',
    'fast': 'vite, comme en plein solve',
}

RESERVED: Final = frozenset({
    'B-x-normal', "B-x'-fast", 'B-y-fast', "B-y'-slow", "B-z'-normal",
    'C-y2', "C-y2-z'", "C-x-x'",
    'D-slice-2', 'D-plain-3', 'D-turned-2',
    'E-reversed', 'E-UF',
    'F-flip-3', 'F-shake-3', 'F-tilt-3',
    'G-2', 'G-5',
})


def describe_hold(hold: str) -> str:
    """
    Tell a hold with the colours of the cube.

    Args:
        hold: The faces above and in front.

    Returns:
        The colours of their centres.

    """
    return f'{ COLOURS[hold[0]] } dessus, { COLOURS[hold[1]] } devant'


def simple_rotations() -> Iterator[Cue]:
    """
    Give the simple rotations.

    Yields:
        Each of them at each pace, a pace never coming twice in a row.

    """
    paces = list(PACES)
    for turn in range(len(paces)):
        for index, (rotation, say) in enumerate(ROTATIONS.items()):
            pace = paces[(turn + index) % len(paces)]
            yield Cue(
                f'B-{ rotation }-{ pace }', f'{ say }, { PACES[pace] }.',
                rotation, pace=pace,
            )


def gestures() -> Iterator[Cue]:
    """
    Give the candidates to pilot the timer with the cube.

    Yields:
        Each of them, three times.

    """
    candidates = (
        ('flip', 'Retourne le cube tête en bas, puis remets-le aussitôt.',
         'x2 x2'),
        ('shake', 'Deux quarts de tour rapides : à gauche, puis retour.',
         "y y'"),
        ('tilt', 'Penche vite le cube sur la droite, puis redresse-le.',
         "z z'"),
    )
    for number in (1, 2, 3):
        for name, say, algorithm in candidates:
            yield Cue(f'F-{ name }-{ number }', say, algorithm, pace='fast')


def algorithms(
        name: str, say: str, *moves: str,
) -> Iterator[Cue]:
    """
    Give some algorithms.

    Args:
        name: What they have in common.
        say: What to say of them.
        moves: The algorithms.

    Yields:
        A cue each.

    """
    for number, algorithm in enumerate(moves, 1):
        yield Cue(
            f'D-{ name }-{ number }', say, algorithm, long=True,
        )


def mark(cues: Iterator[Cue]) -> tuple[Cue, ...]:
    """
    Tell the cues kept aside.

    Args:
        cues: The cues of a block.

    Returns:
        The same ones, marked.

    """
    return tuple(cue._replace(reserved=cue.id in RESERVED) for cue in cues)


TRIAL: Final = Block(
    'essai', 'Essai', 1,
    'Trois consignes pour prendre le rythme. Elles ne comptent pas.',
    (
        Cue('T-moves', "Fais l'algorithme, sans tourner le cube.",
            "R U R' U'", long=True),
        Cue('T-turn', f"{ ROTATIONS['y'] }.", 'y'),
        Cue('T-back', 'Fais un quart de tour à gauche, puis reviens.',
            "y y'"),
    ),
)

BLOCKS: Final[tuple[Block, ...]] = (
    Block(
        'A', 'Immobile', 1,
        'Tu ne fais rien, et le cube non plus. Installe-toi devant une '
        'table.',
        mark(iter((
            Cue('A-table', 'Pose le cube sur la table, jaune dessus et vert '
                'devant. Lâche-le et ne touche plus à rien.',
                kind='still', long=True, seconds=20, angle=5),
            Cue('A-hand', 'Tiens le cube en main comme pour un solve, sans '
                'bouger.',
                kind='still', long=True, seconds=20, angle=35),
        ))),
    ),
    Block(
        'B', 'Rotations simples', 5,
        "C'est tout le cube qui tourne, jamais une face. Regarde bien la "
        'vitesse demandée.',
        mark(simple_rotations()),
    ),
    Block(
        'C', 'Doubles et suites', 4,
        'Deux rotations, ou une double. Enchaîne-les sans te presser.',
        mark(iter((
            Cue('C-x2', "Bascule le cube d'un demi-tour vers l'arrière.",
                'x2'),
            Cue('C-y2', "Tourne le cube d'un demi-tour à plat.", 'y2'),
            Cue('C-z2', "Penche le cube d'un demi-tour sur le côté.", 'z2'),
            Cue("C-x-x'", "Bascule vers l'arrière, puis reviens.", "x x'"),
            Cue("C-y-y'", 'Tourne à gauche, puis reviens.', "y y'"),
            Cue("C-z'-z", 'Penche sur la gauche, puis reviens.', "z' z"),
            Cue('C-x-y', "Bascule vers l'arrière, puis tourne à gauche.",
                'x y', long=True),
            Cue("C-y-x'", 'Tourne à gauche, puis bascule vers toi.',
                "y x'", long=True),
            Cue('C-z-y', 'Penche sur la droite, puis tourne à gauche.',
                'z y', long=True),
            Cue("C-y2-z'", 'Demi-tour à plat, puis penche sur la gauche.',
                "y2 z'", long=True),
            Cue("C-x'-y2", 'Bascule vers toi, puis demi-tour à plat.',
                "x' y2", long=True),
            Cue('C-y-y', "Tourne à gauche, marque un temps d'arrêt, puis "
                'encore à gauche.', 'y y', long=True),
        ))),
    ),
    Block(
        'D', 'Algorithmes', 5,
        "Exécute-les à ta vitesse. L'état du cube n'a pas d'importance : "
        'tu le résoudras plus tard.',
        mark(iter((
            *algorithms(
                'slice', "Fais les tranches, comme tu en as l'habitude.",
                "M M'", "E E'", "S S'", 'M2 U M2 U2 M2 U M2',
            ),
            *algorithms(
                'plain', "Fais l'algorithme, sans tourner le cube.",
                "R U R' U'", "F R U R' U' F'", "R U R' U R U2 R'",
                "R U R' U' R' F R2 U' R' U' R U R' F'",
            ),
            *algorithms(
                'turned', "Fais l'algorithme, rotations comprises.",
                "y R U R' U' y'", "R U' R' y' R' U R",
                "x R' U R' D2 R U' R' D2 R2 x'", "r U R' U' r' F R F'",
            ),
        ))),
    ),
    Block(
        'E', 'Prises', 2,
        "Le cube change de prise, ou passe par la table. La prise de "
        "départ s'affiche en couleur.",
        mark(iter((
            Cue('E-askew', 'Pose le cube sur la table, un coin vers toi. '
                'Lâche-le une seconde, puis reprends-le en main comme '
                'avant.', kind='place', long=True, angle=35),
            Cue('E-reversed', "Pose le cube à l'envers, blanc dessus. "
                'Lâche-le une seconde, puis reprends-le en main comme '
                'avant.', kind='place', long=True, angle=120),
            Cue('E-chair', "Sans changer ta prise, tourne-toi d'un quart de "
                'tour avec ta chaise, et reste ainsi.',
                kind='place', long=True, angle=50, front_free=True),
            Cue('E-UF', "Fais l'algorithme dans cette prise.", "R U R' U'",
                start='UF', long=True),
            Cue('E-DR', "Fais l'algorithme dans cette prise.", "R U R' U'",
                start='DR', long=True),
            Cue('E-FU', "Fais l'algorithme dans cette prise.", "R U R' U'",
                start='FU', long=True),
        ))),
    ),
    Block(
        'F', 'Gestes', 3,
        'Trois gestes qui pourraient piloter le timer. Fais-les comme ils '
        'te viennent.',
        mark(gestures()),
    ),
    Block(
        'G', 'Solves', 6,
        "Cinq solves comme d'habitude, à ton rythme. Profites-en pour "
        'résoudre le cube avant de reprendre.',
        mark(iter(
            Cue(f'G-{ number }', "Résous le cube comme d'habitude.",
                kind='solve')
            for number in range(1, 6)
        )),
    ),
)

CUES: Final[dict[str, Cue]] = {
    cue.id: cue for block in (TRIAL, *BLOCKS) for cue in block.cues
}
