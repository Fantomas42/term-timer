"""Tests for gyroscope."""
import json
import math
import unittest
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import cast

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.translate import translate_moves
from cubing_algs.vcube import VCube

from term_timer.bluetooth.gyroscope import HOLDS
from term_timer.bluetooth.gyroscope import QUARTERS
from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.bluetooth.gyroscope import Quaternion
from term_timer.bluetooth.gyroscope import find_ways
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.orientation import get_orientation_moves
from term_timer.transform import humanize_moves

if TYPE_CHECKING:
    from term_timer.bluetooth.annotations import GyroEventDict
    from term_timer.bluetooth.annotations import MoveEventDict


SESSION: Final = (
    Path(__file__).parent / 'replays' / 'gan_gen4' / 'session.jsonl'
)

# The default one, whatever the configuration says
THRESHOLD: Final = 60.0

# Between two samples of a GAN i4, in nanoseconds
STEP: Final = 90 * MS_TO_NS_FACTOR


def spin(axis: tuple[float, float, float], degrees: float) -> Quaternion:
    """
    Turn around an axis, as whoever holds the cube names it.

    Args:
        axis: The axis.
        degrees: How far, a move without a prime being positive.

    Returns:
        The rotation.

    """
    return Quaternion.from_axis_angle(axis, math.radians(-degrees))


class TestRecordedRotations(unittest.TestCase):
    """Tests for the rotations found in the recorded captures."""

    @staticmethod
    def reconstruct(orientation_faces: CubeOrientation, algo: str) -> Algorithm:
        """
        Reconstruct algorithm with orientation translation.

        Returns:
            Humanized algorithm with orientation applied.

        """
        orientation_moves = get_orientation_moves(orientation_faces)

        return humanize_moves(
            translate_moves(orientation_moves)(
                parse_moves(algo),
            ),
        )

    def check_rotations(
            self,
            source_path: str,
            expected: str,
            reconstructed: str,
            orientation_faces: CubeOrientation,
    ) -> None:
        """Check that rotation detection produces expected results."""
        path = Path(__file__).parent / 'replays' / source_path

        with path.open(encoding='utf-8') as f:
            events = json.load(f)

        moves = []
        tracker = HoldTracker(orientation_faces, THRESHOLD)

        for event in events:
            event_name = event['event']

            if event_name == 'move':
                event = cast('MoveEventDict', event)

                moves.append(event['move'])

            if event_name == 'gyro':
                event = cast('GyroEventDict', event)

                moves.extend(
                    rotation.move for rotation in tracker.take(
                        event['quaternion'], event['clock'],
                    )
                )

        moves_str = ' '.join(moves)
        self.assertEqual(moves_str, expected)

        reconstruction = self.reconstruct(orientation_faces, moves_str)
        self.assertEqual(str(reconstruction), reconstructed)


class TestVarious(TestRecordedRotations):
    """Tests for various rotation scenarios with GAN Gen2 replays."""

    def test_m_m_prime_normal(self) -> None:
        """Test m m prime normal."""
        self.check_rotations(
            'gan_gen2/M-M-normal.json',
            "L' R x' L R' x",
            "M' M", 'DF',
        )

    def test_m_m_prime_slow(self) -> None:
        """Test m m prime slow."""
        self.check_rotations(
            'gan_gen2/M-M-slow.json',
            "L' R x' R' L x",
            "M' M", 'DF',
        )

    def test_triple_m_m_prime_fast(self) -> None:
        """Test triple m m prime fast."""
        self.check_rotations(
            'gan_gen2/triple-M-M-fast.json',
            "L' R x' L R' x R L' x' L R' x R L' x' L R' x",
            "M' M M' M M' M", 'DF',
        )

    def test_octuple_y_speed(self) -> None:
        """Test octuple y speed."""
        self.check_rotations(
            'gan_gen2/octuple-Y-speed.json',
            "y' y' y' y' y' y' y' y'",
            'y y y y y y y y', 'DF',
        )

    def test_alternate_4_y_normal(self) -> None:
        """Test alternate 4 y normal."""
        self.check_rotations(
            'gan_gen2/alternate-4-Y-normal.json',
            "y' y y y'",
            "y y' y' y", 'DF',
        )

    def test_quadruple_y_normal(self) -> None:
        """Test quadruple y normal."""
        self.check_rotations(
            'gan_gen2/quadruple-Y-normal.json',
            "y' y' y' y'",
            'y y y y', 'DF',
        )

    def test_triple_y_slow(self) -> None:
        """Test triple y slow."""
        self.check_rotations(
            'gan_gen2/triple-Y-slow.json',
            "y' y' y'",
            'y y y', 'DF',
        )

    def test_y_t_perm_y(self) -> None:
        """Test y t perm y."""
        self.check_rotations(
            'gan_gen2/Y-Tperm-Y.json',
            "y' B D B' D' B' L B B D' B' D' B D B' L' y",
            "y R U R' U' R' F R R U' R' U' R U R' F' y'", 'DF',
        )

    def test_y_t_perm_y_bis(self) -> None:
        """Test y t perm y bis."""
        self.check_rotations(
            'gan_gen2/Y-Tperm-Y-bis.json',
            "y' B D B' D' B' L B B D' B' D' B D B' L' y",
            "y R U R' U' R' F R R U' R' U' R U R' F' y'", 'DF',
        )


class TestSimpleRotation(TestRecordedRotations):
    """Tests for simple single rotation detection."""

    def test_y_uf(self) -> None:
        """Test y uf."""
        self.check_rotations(
            'gan_gen2/Y-UF.json',
            'y',
            'y', 'UF',
        )

    def test_y_df(self) -> None:
        """Test y df."""
        self.check_rotations(
            'gan_gen2/Y-DF.json',
            "y'",
            'y', 'DF',
        )

    def test_z_df(self) -> None:
        """Test z df."""
        self.check_rotations(
            'gan_gen2/Z-DF.json',
            'z',
            'z', 'DF',
        )


class TestUnsettledSensor(TestRecordedRotations):
    """
    Tests for the captures begun before the sensor was right.

    It woke up in the pose the cube had been left in, a quarter turn away
    from the real one, and took more than 3 s to find the gravity: the
    rotation done meanwhile cannot be told. Only the hold it ends in can.
    """

    def check_end(
            self, source_path: str, orientation_faces: CubeOrientation,
            above: str,
    ) -> None:
        """Check the face above in the end, wherever it was said first."""
        path = Path(__file__).parent / 'replays' / source_path
        tracker = HoldTracker(orientation_faces, THRESHOLD)
        for event in json.loads(path.read_text('utf-8')):
            if event['event'] == 'gyro':
                tracker.take(event['quaternion'], event['clock'])

        self.assertEqual(tracker.hold[0], above)

    def test_x_uf(self) -> None:
        """Test x uf."""
        self.check_end('gan_gen2/X-UF.json', 'UF', 'F')

    def test_x_df(self) -> None:
        """Test x df."""
        self.check_end('gan_gen2/X-DF.json', 'DF', 'F')


class TestSimpleCancelRotation(TestRecordedRotations):
    """Tests for rotation cancellation detection."""

    def test_y_cancel_uf(self) -> None:
        """Test y cancel uf."""
        self.check_rotations(
            'gan_gen2/Y-cancel-UF.json',
            "y y'",
            "y y'", 'UF',
        )

    def test_y_cancel_df(self) -> None:
        """Test y cancel df."""
        self.check_rotations(
            'gan_gen2/Y-cancel-DF.json',
            "y' y",
            "y y'", 'DF',
        )

    def test_x_cancel_uf(self) -> None:
        """Test x cancel uf."""
        self.check_rotations(
            'gan_gen2/X-cancel-UF.json',
            "x x'",
            "x x'", 'UF',
        )

    def test_x_cancel_df(self) -> None:
        """Test x cancel df."""
        self.check_rotations(
            'gan_gen2/X-cancel-DF.json',
            "x' x",
            "x x'", 'DF',
        )

    def test_z_cancel_uf(self) -> None:
        """Test z cancel uf."""
        self.check_rotations(
            'gan_gen2/Z-cancel-UF.json',
            "z z'",
            "z z'", 'UF',
        )

    def test_z_cancel_df(self) -> None:
        """Test z cancel df."""
        self.check_rotations(
            'gan_gen2/Z-cancel-DF.json',
            "z z'",
            "z z'", 'DF',
        )


class TestSimpleQuadruleRotation(TestRecordedRotations):
    """Tests for quadruple rotation detection."""

    def test_quadruple_y_uf(self) -> None:
        """Test quadruple y uf."""
        self.check_rotations(
            'gan_gen2/4-Y-UF.json',
            'y y y y',
            'y y y y', 'UF',
        )

    def test_quadruple_x_uf(self) -> None:
        """Test quadruple x uf."""
        self.check_rotations(
            'gan_gen2/4-X-UF.json',
            'x x x x',
            'x x x x', 'UF',
        )

    def test_quadruple_z_uf(self) -> None:
        """Test quadruple z uf."""
        self.check_rotations(
            'gan_gen2/4-Z-UF.json',
            'z z z z',
            'z z z z', 'UF',
        )


class TestUyURotation(TestRecordedRotations):
    """Tests for U-rotation-U sequence detection."""

    def test_u_y_u_uf(self) -> None:
        """Test u y u uf."""
        self.check_rotations(
            'gan_gen2/U-Y-U-UF.json',
            'U y U',
            'U y U', 'UF',
        )

    def test_u_y_u_df(self) -> None:
        """Test u y u df."""
        self.check_rotations(
            'gan_gen2/U-Y-U-DF.json',
            "D y' D",
            'U y U', 'DF',
        )


class TestSliceCancelRotation(TestRecordedRotations):
    """Tests for slice move rotation cancellation."""

    def test_mp_m_uf(self) -> None:
        """Test mp m uf."""
        self.check_rotations(
            'gan_gen2/Mp-M-UF.json',
            "R' L x R L' x'",
            "M' M", 'UF',
        )

    def test_mp_m_df(self) -> None:
        """Test mp m df."""
        self.check_rotations(
            'gan_gen2/Mp-M-DF.json',
            "R L' x' L R' x",
            "M' M", 'DF',
        )

    def test_s_sp_uf(self) -> None:
        """Test s sp uf."""
        self.check_rotations(
            'gan_gen2/S-Sp-UF.json',
            "B F' z F B' z'",
            "S S'", 'UF',
        )

    def test_s_sp_df(self) -> None:
        """Test s sp df."""
        self.check_rotations(
            'gan_gen2/S-Sp-DF.json',
            "B F' z F B' z'",
            "S S'", 'DF',
        )

    def test_e_ep_uf(self) -> None:
        """Test e ep uf."""
        self.check_rotations(
            'gan_gen2/E-Ep-UF.json',
            "U D' y' D U' y",
            "E E'", 'UF',
        )

    def test_e_ep_df(self) -> None:
        """Test e ep df."""
        self.check_rotations(
            'gan_gen2/E-Ep-DF.json',
            "D U' y U D' y'",
            "E E'", 'DF',
        )


class TestSexyStableRotation(TestRecordedRotations):
    """Tests for sexy move with stable orientation."""

    def test_sexy_move_uf(self) -> None:
        """Test sexy move uf."""
        self.check_rotations(
            'gan_gen2/sexy-move-UF.json',
            "R U R' U'",
            "R U R' U'", 'UF',
        )

    def test_sexy_move_df(self) -> None:
        """Test sexy move df."""
        self.check_rotations(
            'gan_gen2/sexy-move-DF.json',
            "L D L' D'",
            "R U R' U'", 'DF',
        )


class TestSexyYSexyRotation(TestRecordedRotations):
    """Tests for sexy move with Y rotation between repetitions."""

    def test_sexy_y_sexy_move_uf(self) -> None:
        """Test sexy y sexy move uf."""
        self.check_rotations(
            'gan_gen2/sexy-Y-sexy-UF.json',
            "R U R' U' y B U B' U'",
            "R U R' d' R U R' U'", 'UF',
        )

    def test_sexy_y_sexy_move_df(self) -> None:
        """Test sexy y sexy move df."""
        self.check_rotations(
            'gan_gen2/sexy-Y-sexy-DF.json',
            "L D L' D' y' B D B' D'",
            "R U R' d' R U R' U'", 'DF',
        )


class TestSexyVariationRotation(TestRecordedRotations):
    """Tests for sexy move variations with rotations."""

    def test_sexy_y_r_df(self) -> None:
        """Test sexy y r df."""
        self.check_rotations(
            'gan_gen2/sexy-Y-R-DF.json',
            "L D L' D' y' B",
            "R U R' d' R", 'DF',
        )

    def test_x_x_sexy_y_df(self) -> None:
        """Test x x sexy y df."""
        self.check_rotations(
            'gan_gen2/X-Y-sexy-Y-DF.json',
            "x' y' D F D' F' y'",
            "x y R U R' d'", 'DF',
        )


class TestRecordedSession(unittest.TestCase):
    """The hold is the right one all along the session of a GAN i4."""

    @staticmethod
    def hold_after(start: CubeOrientation, algorithm: str) -> str:
        """
        Tell how a cube is held after an algorithm, its centres telling it.

        Args:
            start: How it was held.
            algorithm: What was done, slices and rotations included.

        Returns:
            The faces above and in front.

        """
        cube = VCube()
        cube.rotate(get_orientation_moves(start))
        if algorithm:
            cube.rotate(parse_moves(algorithm))

        return cube.state[4] + cube.state[22]

    def test_session(self) -> None:
        """Every cue starts, then ends, in the hold it was asked in."""
        tracker = HoldTracker('DF', THRESHOLD)
        cue: dict[str, Any] = {}
        judged = 0

        for line in SESSION.read_text('utf-8').splitlines():
            entry = json.loads(line)
            event = entry['event']
            if event == 'gyro':
                tracker.take(entry['quaternion'], entry['clock'])
            elif event == 'cue':
                cue = entry
            elif event == 'phase' and entry['phase'] == 'do':
                begun = tracker.hold
            elif event == 'result' and entry['id'] == 'T-moves':
                # What a scramble does: moves done in a known hold
                self.assertTrue(tracker.anchor('DF'))
            elif (
                    event == 'result' and entry['good']
                    and cue['kind'] in {'turn', 'still'}
            ):
                judged += 1
                with self.subTest(cue=cue['id']):
                    self.assertEqual(begun, cue['start'])
                    self.assertEqual(
                        tracker.hold,
                        self.hold_after(cue['start'], cue['algorithm']),
                    )

        self.assertGreater(judged, 50)


class TestHoldTracker(unittest.TestCase):
    """What a tracker makes of a cube turned by the book."""

    X, Y, Z = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)

    def setUp(self) -> None:
        """Hold a cube in the usual way."""
        self.clock = 0
        self.tracker = HoldTracker('DF', THRESHOLD)
        self.pose = HOLDS['DF']
        self.assertEqual(self.show(self.pose), [])

    def show(self, pose: Quaternion, step: int = STEP) -> list[str]:
        """
        Give a sample.

        Args:
            pose: How the cube is, for whoever holds it.
            step: The time since the former one.

        Returns:
            The rotations found.

        """
        self.clock += step
        self.pose = pose

        return [
            rotation.move for rotation in self.tracker.take(
                pose.to_dict(), self.clock,
            )
        ]

    def turn(
            self, axis: tuple[float, float, float], degrees: float,
            steps: int = 6,
    ) -> list[str]:
        """
        Turn the whole cube, little by little.

        Args:
            axis: The axis.
            degrees: How far.
            steps: The samples it takes.

        Returns:
            The rotations found.

        """
        start, found = self.pose, []
        for index in range(1, steps + 1):
            found += self.show(
                spin(axis, degrees * index / steps).multiply(start),
            )

        return found

    def test_holds(self) -> None:
        """There are 24 holds, each named by its faces above and in front."""
        self.assertEqual(len(HOLDS), 24)
        for name, pose in HOLDS.items():
            with self.subTest(hold=name):
                self.assertEqual(pose.find_hold(), name)

    def test_quarters(self) -> None:
        """A quarter turn is told in the frame of the usual hold."""
        self.assertEqual(self.turn(self.Y, 90), ["y'"])
        self.assertEqual(self.tracker.hold, 'DL')
        self.assertEqual(self.turn(self.X, -90), ['x'])

    def test_no_drift(self) -> None:
        """Quarter turns never quite whole do not add up."""
        for _ in range(12):
            self.assertEqual(self.turn(self.Y, 80), ["y'"])
            # The hand finds its place again
            self.turn(self.Y, 10)
        self.assertEqual(self.tracker.hold, 'DF')

    def test_wobble(self) -> None:
        """A cube tilted, then put back, was not turned."""
        for axis in (self.X, self.Y, self.Z):
            with self.subTest(axis=axis):
                self.assertEqual(self.turn(axis, 50), [])
                self.assertEqual(self.turn(axis, -50), [])
        self.assertEqual(self.tracker.hold, 'DF')

    def test_half_turn_at_once(self) -> None:
        """A half turn between two samples is two quarters, either way."""
        self.assertIn(self.show(HOLDS['UB']), (['x', 'x'], ["x'", "x'"]))
        self.assertEqual(self.tracker.hold, 'UB')

    def test_diagonal(self) -> None:
        """Two quarter turns between two samples end in the right hold."""
        target = QUARTERS['y'].multiply(QUARTERS['x']).multiply(HOLDS['DF'])
        self.assertEqual(len(self.show(target)), 2)
        self.assertEqual(self.tracker.hold, target.find_hold())

    def test_date(self) -> None:
        """A rotation is dated when half done, not when noticed."""
        started = self.clock
        found = []
        for index in range(1, 10):
            self.clock += STEP
            found += self.tracker.take(
                spin(self.Y, index * 10).multiply(HOLDS['DF']).to_dict(),
                self.clock,
            )
        self.assertEqual([rotation.move for rotation in found], ["y'"])
        self.assertAlmostEqual(
            found[0].clock, started + 4.5 * STEP, delta=STEP / 100,
        )

    def test_picked_upside_down(self) -> None:
        """The face above is right from the first sample, and is not sure."""
        tracker = HoldTracker('DF', THRESHOLD)
        tracker.take(HOLDS['UF'].to_dict(), 0)
        self.assertEqual(tracker.hold, 'UF')
        self.assertFalse(tracker.sure)

    def test_anchor(self) -> None:
        """The front is learnt, whatever it was taken for."""
        self.turn(self.Y, 90)
        self.assertEqual(self.tracker.hold, 'DL')
        self.assertTrue(self.tracker.anchor('DF'))
        self.assertTrue(self.tracker.sure)
        self.assertEqual(self.tracker.hold, 'DF')
        self.assertEqual(self.show(self.pose), [])

    def test_anchor_refused(self) -> None:
        """The gravity wins over whoever says another face is above."""
        self.assertFalse(self.tracker.anchor('UF'))
        self.assertFalse(self.tracker.sure)
        self.assertEqual(self.tracker.hold, 'DF')

    def test_anchor_too_soon(self) -> None:
        """Nothing is learnt before the first sample."""
        self.assertFalse(HoldTracker('DF', THRESHOLD).anchor('DF'))

    def test_slow_yaw(self) -> None:
        """Whoever holds the cube may turn slowly, a chair for one."""
        for _ in range(90):
            self.assertEqual(self.turn(self.Y, 1, steps=1), [])
            for _ in range(5):
                self.assertEqual(self.show(self.pose), [])
        self.assertEqual(self.tracker.hold, 'DF')

    def test_long_silence(self) -> None:
        """A sample coming late, or twice, breaks nothing."""
        self.assertEqual(self.show(self.pose, 60 * SECOND), [])
        self.assertEqual(self.show(self.pose, 0), [])
        self.assertEqual(self.tracker.hold, 'DF')

    def test_no_rotation(self) -> None:
        """Nothing turned has no axis, and nothing at all is no turn."""
        still = ((1.0, 0.0, 0.0), 0.0)
        self.assertEqual(
            Quaternion(1.0, 0.0, 0.0, 0.0).to_axis_angle(), still,
        )
        self.assertEqual(
            Quaternion(0.0, 0.0, 0.0, 0.0).normalize(),
            Quaternion(1.0, 0.0, 0.0, 0.0),
        )

    def test_axis_and_angle(self) -> None:
        """An axis and an angle come back as they were given."""
        axis, angle = Quaternion.from_axis_angle(
            (0.0, 1.0, 0.0), 1.5,
        ).to_axis_angle()
        self.assertAlmostEqual(angle, 1.5)
        for value, expected in zip(axis, (0.0, 1.0, 0.0), strict=True):
            self.assertAlmostEqual(value, expected)

    def test_no_way(self) -> None:
        """Nothing leads to a hold that does not exist."""
        self.assertEqual(find_ways('UF', 'UD'), [])
