from qrza.core.sql import split_statements


def test_splits_on_line_ending_semicolons_outside_function_bodies() -> None:
    script = """
-- a comment; ignored
CREATE TABLE t (id int);
CREATE FUNCTION f() RETURNS int LANGUAGE plpgsql AS $$
BEGIN
    RETURN 1;
END $$;
SELECT 1
"""
    assert split_statements(script) == [
        "CREATE TABLE t (id int);",
        "CREATE FUNCTION f() RETURNS int LANGUAGE plpgsql AS $$\nBEGIN\n    RETURN 1;\nEND $$;",
        "SELECT 1",
    ]
