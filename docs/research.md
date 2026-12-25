# Source register and validation protocol

Reviewed 2026-12-22. Reference quantities are converted to SI before propagation. Mission Studio is an educational model. A successful benchmark tests the stated equation. It cannot certify an actual vehicle or trajectory.

## Flight mechanics

* JPL Solar System Dynamics, [Astrodynamic Parameters](https://ssd.jpl.nasa.gov/astro_par.html), DE440. Earth and lunar gravitational parameters in km³/s² are 398600.435507 and 4902.800118. Multiply by 10⁹. For Mars alone use 42828.37362 from MAR097 in [Planetary Satellite Physical Parameters](https://ssd.jpl.nasa.gov/sats/phys_par/sep.html). The latter also gives the lunar mean radius, 1737.4 km.
* JPL, [Planetary Physical Parameters](https://ssd.jpl.nasa.gov/planets/phys_par.html). Mean radii for Earth and Mars are 6371.0084 and 3389.50 km. Sidereal days are 0.99726968 and 1.02595676 Earth days. The spherical model uses Newtonian gravity at mean radius. The launch pad and atmosphere do not rotate. Rotation enters the synchronous-orbit check only. No J2 term, ground track or inclination prediction.
* NOAA, NASA and USAF, [U.S. Standard Atmosphere, 1976](https://ntrs.nasa.gov/citations/19770009539), NOAA-S/T 76-1562. Density is sampled by geometric altitude from Ralph Carmichael's [PDAS Table 1](https://www.pdas.com/bigtables.html). Use log interpolation, dry air and no weather forecast. Mars uses an assumed scale height and density. The Moon has zero aerodynamic drag in this model.
* NASA Glenn, [Drag Equation](https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/drag-equation/) and [Ideal Rocket Equation](https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/ideal-rocket-equation/). Cd and area enter as an effective product. The staged calculation excludes atmospheric and gravity losses.
* NASA MSFC, [Aerospace Castings, RS-25 technical specifications, p. 11](https://ntrs.nasa.gov/api/citations/20170012457/downloads/20170012457.pdf#page=11). The optional reference configuration uses 490847 lbf and 452 s at altitude. Constant thrust, throttling envelope, stage integration and vehicle masses are assumptions. This is no reconstruction of a flight vehicle.
* NASA, [Basics of Space Flight, chapter 3](https://science.nasa.gov/learn/basics-of-space-flight/chapter3-3/). Two-body motion and orbit transfers. W. H. Clohessy and R. S. Wiltshire, [Terminal Guidance System for Satellite Rendezvous](https://doi.org/10.2514/8.8704), 1960. The port model uses the repository's exact linear state transition in the orbital plane. The contact thresholds are simulation rules.

## Marketplace and costs

* [Stripe India standard pricing](https://stripe.com/in/pricing) lists 2% for cards issued in India. [Stripe Connect pricing](https://stripe.com/in/connect/pricing) is separate. Check country, account eligibility, international cards, taxes and contracted pricing before launch.
* Stripe [destination charges](https://docs.stripe.com/connect/destination-charges), [signature verification](https://docs.stripe.com/webhooks/signature) and [checkout fulfillment](https://docs.stripe.com/checkout/fulfillment) inform the server-priced order, event deduplication and reversal design.
* [Amazon S3 pricing](https://aws.amazon.com/s3/pricing/) varies by region, storage class, requests and transfer. AWS [replication cost example](https://aws.amazon.com/blogs/storage/monitor-data-transfer-costs-related-to-amazon-s3-replication/) uses USD 0.023/GB-month. Use it as a scenario input only.
* CommandCode [model page](https://commandcode.ai/models/deepseek-v4-flash), [Go rate table](https://commandcode.ai/docs/plans/go) and [pricing limits](https://commandcode.ai/docs/resources/pricing-limits). Provider pricing can change independently of this application.

[Business model](business_model.md) records the per-token calculation and the
[Razorpay payment gateway comparison](https://razorpay.com/pricing/). The proposed tier
prices are internal hypotheses. No willingness-to-pay study has been conducted.

## Release checks

Record the exact configuration, model version and seeds. Compare integrator output against a circular solution over a complete orbit and repeat with half steps. Compare against tabulated density at knots and withheld heights. Exercise fuel depletion, stage mass, swept contacts, failure windows, determinism and mission thresholds. Keep the analytical reference separate from the simulated result. A failed tolerance blocks CI. Record limits and sensitivity intervals in [physics validation](physics_validation.md).

For commerce, use isolated accounts and test keys. Check failed signatures, repeat delivery, reversed transactions, role and ownership boundaries and balance reconciliation. A seeded sample is an authored scenario with calculated feasibility. Customer activity must originate from a transaction or verified run.

## Analysis core reference register

Reviewed for the analysis extension on 2026-12-22. Machine-readable keys are in `analysis/constants.py`. The tolerances in the [verification harness](validation.md) are project acceptance criteria. They are separate from the precision of the cited measurements.

### Gravity, geometry and time

* The JPL GM and mean-radius tables above supply the central monopoles. The [NASA Sun Fact Sheet](https://nssdc.gsfc.nasa.gov/planetary/factsheet/sunfact.html) gives the 695,700 km solar radius. JPL's [approximate planetary elements](https://ssd.jpl.nasa.gov/planets/approx_pos.html) supply a reference for the circular Mars approximation. Rotation periods, flattenings and shape metadata use the simplified conventions in [analysis_core.md](analysis_core.md).
* NASA GMAT gravity files [EGM96](https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/earth/EGM96.cof), [LP165P](https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/luna/LP165P.cof) and [Mars50c](https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/mars/Mars50c.cof). Only the normalized degree 2–6 order-zero coefficients and reference radii are used. The JPL monopoles are retained. See [ICGEM file format](https://icgem.gfz-potsdam.de/docs/ICGEM-Format-2023.pdf) and [FreeFlyer J2 perturbation](https://ai-solutions.com/_freeflyeruniversityguide/j2_perturbation.htm).
* US Naval Observatory [approximate sidereal time](https://aa.usno.navy.mil/faq/GAST) and [approximate solar coordinates](https://aa.usno.navy.mil/faq/sun_approx). The [Astronomy Answers lunar position discussion](https://www.aa.quae.nl/en/reken/hemelpositie.html) describes the limitations of simple lunar motion. The implementation's truncated lunar coefficients and fixed obliquity approximation are engineering assumptions checked against a few DE432s states.
* [NAIF leap second kernel 0012](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/lsk/naif0012.tls) and [IERS Bulletin C 72](https://datacenter.iers.org/data/html/bulletinc-072.html). Check the next bulletin before extending the time horizon. Exact ET conversions require a local LSK with [STR2ET](https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/C/cspice/str2et_c.html).
* NAIF [two-body propagator](https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/FORTRAN/spicelib/prop2b.html), [DE432s planetary SPK directory](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/) and [state transforms](https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/C/cspice/sxform_c.html). See the [fixture procedure and digests](../spaceforge_mvp/analysis/validation/README.md).

### Integration, uncertainty and subsystems

* J. R. Dormand and P. J. Prince, [A family of embedded Runge-Kutta formulae](https://doi.org/10.1016/0771-050X(80)90013-3), 1980. The local solver uses a cubic Hermite interpolant. [SciPy RK45](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.RK45.html) describes a different dense extension of this pair.
* [NIST Engineering Statistics Handbook, confidence intervals for proportions](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) for Wilson score limits.
* NASA Small Spacecraft Technology State of the Art chapters on [power](https://www.nasa.gov/smallsat-institute/sst-soa/power-subsystems/), [guidance, navigation and control](https://www.nasa.gov/smallsat-institute/sst-soa/guidance-navigation-and-control/) and [thermal control](https://www.nasa.gov/smallsat-institute/sst-soa/thermal-control/) support the subsystem choices. All vehicle dimensions, component capacities, controller gains and operational limits are engineering assumptions. The sources do not validate these designs.
* ITU-R P.525 (2024), [Calculation of free-space attenuation](https://www.itu.int/rec/R-REC-P.525/en), supplies the free-space path-loss form used by the design calculators. NASA, [Basics of Space Flight, chapter 3](https://science.nasa.gov/learn/basics-of-space-flight/chapter3-3/), supports the Hohmann-transfer screening form. The wider curriculum and research audit is in [aerospace curriculum review](aerospace_curriculum_review.md).
* Interchange, packet profiles and the intended scope of evidence are covered in [standards mapping](standards_mapping.md).

## Identity and assurance references

* [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html) and [OASIS SAML 2.0 Core](https://docs.oasis-open.org/security/saml/v2.0/saml-core-2.0-os.pdf) inform the signed-assertion profiles. [RFC 7643](https://www.rfc-editor.org/rfc/rfc7643) and [RFC 7644](https://www.rfc-editor.org/rfc/rfc7644) inform the SCIM Users subset. See [security](security.md) for implemented limits.
* [RFC 6238](https://www.rfc-editor.org/rfc/rfc6238) describes TOTP. [RFC 8032](https://www.rfc-editor.org/rfc/rfc8032) describes EdDSA including Ed25519. SpaceForge uses existing libraries and its own checksum-list packaging convention.
* [AICPA Trust Services Criteria with revised points of focus](https://www.aicpa-cima.com/resources/download/2017-trust-services-criteria-with-revised-points-of-focus-2022) and the [SOC suite overview](https://www.aicpa-cima.com/resources/landing/system-and-organization-controls-soc-suite-of-services) provide the terminology for the engineering review.
* [ISO/IEC 27001:2022](https://www.iso.org/standard/27001) describes information security management system requirements. [ISO/IEC 27002:2022](https://www.iso.org/standard/75652.html) covers information security controls. The [Annex A overview](https://www.isms.online/iso-27001/annex-a-2022/) is a secondary navigation aid. Validate applicability against the licensed standards and deployment scope. The [mapping](compliance_mapping.md) is selective.
* For legal review consult the [EU GDPR text](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng), [India Digital Personal Data Protection Act](https://www.meity.gov.in/static/uploads/2024/02/Digital-Personal-Data-Protection-Act-2023.pdf), [ITAR](https://www.ecfr.gov/current/title-22/chapter-I/subchapter-M) and [EAR](https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C). Check applicable amendments, commencement dates, rules and licenses with counsel. These references make no determination about customer data.

The [SpaceTry paper review and Apophis study](spacetry_review.md) documents the controlled obstacle experiment, JPL data sources and outstanding validation needs.
