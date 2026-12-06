import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import generate  # noqa: E402

PING = {"type": 2, "request": [{"name": "token", "type": "u32"}]}


def schema_with(**operations: dict[str, object]) -> generate.Schema:
    return generate.parse_schema({"operations": operations})


class CommittedOutputs(unittest.TestCase):
    def test_generated_files_match_the_schema(self) -> None:
        outputs = generate.render_outputs(generate.load_schema(generate.SCHEMA_PATH))
        self.assertEqual(generate.stale_outputs(outputs), [])


class Parsing(unittest.TestCase):
    def test_operations_are_ordered_by_type(self) -> None:
        schema = schema_with(late={**PING, "type": 9}, early={**PING, "type": 3})
        self.assertEqual([operation.name for operation in schema.operations], ["early", "late"])

    def test_messages_are_named_after_operation_and_direction(self) -> None:
        schema = schema_with(ping={**PING, "response": []})
        self.assertEqual([message.name for message in schema.messages], ["ping_request", "ping_response"])

    def test_rejects_an_unknown_field_type(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "unknown type"):
            schema_with(bad={"type": 1, "request": [{"name": "x", "type": "u128"}]})

    def test_rejects_rest_before_the_last_field(self) -> None:
        fields = [{"name": "data", "type": "rest"}, {"name": "after", "type": "u8"}]
        with self.assertRaisesRegex(generate.SchemaError, "last field"):
            schema_with(bad={"type": 1, "request": fields})

    def test_rejects_duplicate_field_names(self) -> None:
        fields = [{"name": "x", "type": "u8"}, {"name": "x", "type": "u16"}]
        with self.assertRaisesRegex(generate.SchemaError, "duplicate field"):
            schema_with(bad={"type": 1, "request": fields})

    def test_rejects_a_field_with_extra_keys(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "exactly"):
            schema_with(bad={"type": 1, "request": [{"name": "x", "type": "u8", "size": 4}]})

    def test_rejects_two_operations_with_one_type(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "share a type"):
            schema_with(first=PING, second=PING)

    def test_rejects_a_type_outside_sixteen_bits(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "type must be"):
            schema_with(bad={**PING, "type": 0x10000})

    def test_rejects_an_operation_without_messages(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "request or a response"):
            schema_with(bad={"type": 1})

    def test_rejects_names_that_are_not_snake_case(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "snake case"):
            schema_with(Bad=PING)

    def test_rejects_duplicate_enum_values(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "duplicate value"):
            generate.parse_schema({"enums": {"role": {"agent": 0, "probe": 0}}})


class Rendering(unittest.TestCase):
    def test_layout_rows_follow_field_order(self) -> None:
        fields = [{"name": "first", "type": "u8"}, {"name": "second", "type": "text"}]
        source = generate.render_c_source(schema_with(demo={"type": 5, "response": fields}))
        self.assertLess(source.index("RC3DS_FIELD_U8"), source.index("RC3DS_FIELD_TEXT"))
        self.assertIn("{RC3DS_TYPE_DEMO, 2, DEMO_RESPONSE_FIELDS}", source)


if __name__ == "__main__":
    unittest.main()
