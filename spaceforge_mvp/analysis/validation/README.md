# Independent state fixtures

Generated with CSPICE N0067 via SpiceyPy 6.0.0. Use the local kernel from [NAIF](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de432s.bsp), SHA-256 363f32e14f5255359ac32c4d38080cf28ab55564a5e16696a75f63394b666e9b. The kernel is excluded from distributions.

From the repository root run `python3 examples/generate_reference.py /path/to/de432s.bsp > runs/reference.json`. Check with `sha256sum runs/reference.json`. The recorded file digest is d3c5e683214053c18d948b380a96e70c9c94b2de45b5c3e409ab544b46c6b420. Floating-point libraries can change the last digits. Review a numerical diff before replacing a fixture.

PROP2B propagates an arbitrary initial geocentric state in km and km/s under a supplied GM. SPKPOS provides geometric Earth-relative equatorial J2000 vectors in km at ET seconds past J2000, without aberration. The comparison to approximate coordinates of date includes axis mismatch. These four epochs do not establish a global accuracy bound.
