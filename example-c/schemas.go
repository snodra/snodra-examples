package main

import (
	"embed"
	"io/fs"
)

// The shared schemas (contracts/messages.md, "Which types have schema files"): byte-for-byte copies of
// contracts/schemas/, which go:embed cannot reach from this module. TestSchemasMatchContracts compares them with the
// originals, and the Dockerfile refuses to build an image from copies that drifted.
//
//go:embed schemas/*.json
var schemaFiles embed.FS

// schema is the checked-in file schemas/<name>, as written. A missing file is a programming error: the test of every
// override reads them all.
func schema(name string) []byte {
	data, err := schemaFiles.ReadFile("schemas/" + name)
	if err != nil {
		panic("example-c: no embedded schema " + name)
	}
	return data
}

// embeddedSchemaNames is every file in schemas/.
func embeddedSchemaNames() []string {
	entries, err := fs.ReadDir(schemaFiles, "schemas")
	if err != nil {
		panic(err)
	}
	names := make([]string, 0, len(entries))
	for _, e := range entries {
		names = append(names, e.Name())
	}
	return names
}
