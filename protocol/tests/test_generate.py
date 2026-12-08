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
        with self.assertRaisesRegex(generate.SchemaError, "optionally"):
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


class Enums(unittest.TestCase):
    def schema(self, field: dict[str, str]) -> generate.Schema:
        document = {
            "enums": {"role": {"agent": 0}},
            "operations": {"demo": {"type": 1, "response": [field]}},
        }
        return generate.parse_schema(document)

    def test_a_field_may_name_an_enum(self) -> None:
        schema = self.schema({"name": "role", "type": "u8", "enum": "role"})
        self.assertEqual(schema.messages[0].fields[0].enum, "role")

    def test_rejects_an_unknown_enum(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "unknown enum"):
            self.schema({"name": "role", "type": "u8", "enum": "colour"})

    def test_rejects_an_enum_on_a_text_field(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "unsigned integer"):
            self.schema({"name": "role", "type": "text", "enum": "role"})


class Constants(unittest.TestCase):
    def test_constants_reach_both_languages(self) -> None:
        schema = generate.parse_schema({"constants": {"default_port": 17500}})
        self.assertIn("#define RC3DS_DEFAULT_PORT 17500\n", generate.render_c_header(schema))
        self.assertIn("\nDEFAULT_PORT = 17500\n", generate.render_python(schema))

    def test_rejects_a_constant_that_is_not_an_integer(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "must be an integer"):
            generate.parse_schema({"constants": {"default_port": "17500"}})


class Records(unittest.TestCase):
    ENTRY = {"fields": [{"name": "size", "type": "u32"}, {"name": "name", "type": "text"}]}
    LISTING = {"type": 7, "response": [{"name": "entries", "type": "rest", "record": "entry"}]}

    def schema(self, **records: dict[str, object]) -> generate.Schema:
        return generate.parse_schema({"records": records, "operations": {"listing": self.LISTING}})

    def test_a_record_gets_a_struct_and_a_layout_without_a_type(self) -> None:
        schema = self.schema(entry=self.ENTRY)
        header = generate.render_c_header(schema)
        source = generate.render_c_source(schema)
        self.assertIn("} rc3ds_entry;", header)
        self.assertIn("extern const rc3ds_layout RC3DS_ENTRY_LAYOUT;", header)
        self.assertIn("#define RC3DS_LAYOUT_COUNT 2", header)
        self.assertIn("const rc3ds_layout RC3DS_ENTRY_LAYOUT = {0, 2, ENTRY_FIELDS};", source)
        self.assertIn("    &RC3DS_ENTRY_LAYOUT,", source)

    def test_python_types_a_record_sequence_as_a_tuple(self) -> None:
        python = generate.render_python(self.schema(entry=self.ENTRY))
        self.assertIn("class Entry(Record):", python)
        self.assertIn('Field("entries", FieldType.REST, record=Entry)', python)
        self.assertIn("    entries: tuple[Entry, ...]", python)
        self.assertIn("import Field, FieldType, Message, Record", python)
        self.assertLess(python.index("class Entry("), python.index("class ListingResponse("))

    def test_python_imports_record_only_when_needed(self) -> None:
        self.assertNotIn("Record", generate.render_python(schema_with(ping=PING)))

    def test_rejects_an_unknown_record(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "unknown record"):
            self.schema()

    def test_rejects_a_record_on_a_field_that_is_not_rest(self) -> None:
        listing = {"type": 7, "response": [{"name": "entries", "type": "u8", "record": "entry"}]}
        with self.assertRaisesRegex(generate.SchemaError, "needs the 'rest' type"):
            generate.parse_schema({"records": {"entry": self.ENTRY}, "operations": {"l": listing}})

    def test_rejects_rest_inside_a_record(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "cannot appear in a record"):
            self.schema(entry={"fields": [{"name": "data", "type": "rest"}]})

    def test_rejects_an_empty_record(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "at least one field"):
            self.schema(entry={"fields": []})

    def test_rejects_a_record_named_like_a_message(self) -> None:
        with self.assertRaisesRegex(generate.SchemaError, "clashes"):
            generate.parse_schema(
                {
                    "records": {"entry": self.ENTRY, "listing_response": self.ENTRY},
                    "operations": {"listing": self.LISTING},
                }
            )


class Rendering(unittest.TestCase):
    def test_python_messages_carry_type_fields_and_enum_annotations(self) -> None:
        document = {
            "enums": {"role": {"agent": 0}},
            "operations": {
                "demo": {
                    "type": 5,
                    "response": [
                        {"name": "role", "type": "u8", "enum": "role"},
                        {"name": "label", "type": "text"},
                    ],
                }
            },
        }
        source = generate.render_python(generate.parse_schema(document))
        self.assertIn("class Role(IntEnum):\n    AGENT = 0\n", source)
        self.assertIn("class DemoResponse(Message):\n    TYPE: ClassVar[int] = 5\n", source)
        self.assertIn('Field("role", FieldType.U8, Role),', source)
        self.assertIn("    role: Role\n    label: str\n", source)

    def test_bytes_are_a_span_in_c_and_bytes_in_python(self) -> None:
        fields = [{"name": "key", "type": "bytes"}]
        schema = schema_with(demo={"type": 5, "response": fields})
        self.assertIn("    rc3ds_span key;\n", generate.render_c_header(schema))
        self.assertIn("{RC3DS_FIELD_BYTES, offsetof(", generate.render_c_source(schema))
        python = generate.render_python(schema)
        self.assertIn('Field("key", FieldType.BYTES)', python)
        self.assertIn("    key: bytes\n", python)

    def test_c_registry_lists_every_layout(self) -> None:
        schema = schema_with(ping={**PING, "response": []})
        self.assertIn("#define RC3DS_LAYOUT_COUNT 2\n", generate.render_c_header(schema))
        self.assertIn(
            "    &RC3DS_PING_REQUEST_LAYOUT,\n    &RC3DS_PING_RESPONSE_LAYOUT,\n};",
            generate.render_c_source(schema),
        )

    def test_an_empty_message_has_a_layout_but_no_struct(self) -> None:
        schema = schema_with(stop={"type": 7, "request": []})
        self.assertNotIn("typedef struct", generate.render_c_header(schema))
        self.assertIn(
            "RC3DS_STOP_REQUEST_LAYOUT = {RC3DS_TYPE_STOP, 0, NULL};",
            generate.render_c_source(schema),
        )
        self.assertIn("FIELDS: ClassVar[tuple[Field, ...]] = ()\n", generate.render_python(schema))

    def test_python_single_field_table_stays_on_one_line(self) -> None:
        source = generate.render_python(schema_with(ping=PING))
        self.assertIn('= (Field("token", FieldType.U32),)\n', source)

    def test_layout_rows_follow_field_order(self) -> None:
        fields = [{"name": "first", "type": "u8"}, {"name": "second", "type": "text"}]
        source = generate.render_c_source(schema_with(demo={"type": 5, "response": fields}))
        self.assertLess(source.index("RC3DS_FIELD_U8"), source.index("RC3DS_FIELD_TEXT"))
        self.assertIn("{RC3DS_TYPE_DEMO, 2, DEMO_RESPONSE_FIELDS}", source)


if __name__ == "__main__":
    unittest.main()
