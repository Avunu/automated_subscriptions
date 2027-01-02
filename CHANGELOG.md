# Changelog

## [16.1.2](https://github.com/Avunu/automated_subscriptions/compare/v16.1.1...v16.1.2) (2027-01-02)


### Bug Fixes

* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml ([d267d75](https://github.com/Avunu/automated_subscriptions/commit/d267d75bf16883ac92b30a14ae586cb1991ec51b))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml from 0.6.0 to 0.7.0 in the actions group ([#126](https://github.com/Avunu/automated_subscriptions/issues/126)) ([d267d75](https://github.com/Avunu/automated_subscriptions/commit/d267d75bf16883ac92b30a14ae586cb1991ec51b))
* **deps:** bump https://github.com/agritheory/test_utils ([6ef440b](https://github.com/Avunu/automated_subscriptions/commit/6ef440bc5848c54f81d51b543d0bcd98e4e09fab))
* **deps:** bump https://github.com/agritheory/test_utils from v1.31.1 to 1.31.2 in the test-utils group ([#127](https://github.com/Avunu/automated_subscriptions/issues/127)) ([6ef440b](https://github.com/Avunu/automated_subscriptions/commit/6ef440bc5848c54f81d51b543d0bcd98e4e09fab))

## [16.1.1](https://github.com/Avunu/automated_subscriptions/compare/v16.1.0...v16.1.1) (2026-12-27)


### Bug Fixes

* accept the to_date newer ERPNext passes to get_items_from_plans ([#120](https://github.com/Avunu/automated_subscriptions/issues/120)) ([ae105ad](https://github.com/Avunu/automated_subscriptions/commit/ae105ad3ea06ffd662f2b8277b5ac56efd19d13f))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml ([37375b3](https://github.com/Avunu/automated_subscriptions/commit/37375b30bcf60bc599ba28af7a72a87a564b09c4))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml ([ccc4a9c](https://github.com/Avunu/automated_subscriptions/commit/ccc4a9c1130ee0f0edf326b73a02cb0c167c4c85))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml from 0.4.1 to 0.4.2 in the actions group ([#95](https://github.com/Avunu/automated_subscriptions/issues/95)) ([ccc4a9c](https://github.com/Avunu/automated_subscriptions/commit/ccc4a9c1130ee0f0edf326b73a02cb0c167c4c85))
* **deps:** bump Avunu/site-docs/.github/workflows/check-docs.yml from 0.4.2 to 0.6.0 in the actions group ([#113](https://github.com/Avunu/automated_subscriptions/issues/113)) ([37375b3](https://github.com/Avunu/automated_subscriptions/commit/37375b30bcf60bc599ba28af7a72a87a564b09c4))
* **deps:** bump the flake-inputs group across 1 directory with 2 updates ([#116](https://github.com/Avunu/automated_subscriptions/issues/116)) ([ed60ed7](https://github.com/Avunu/automated_subscriptions/commit/ed60ed7b2b4eb6b0844500c69c19efa9f00338e2))
* **deps:** correct the payments range, pin frappe-nix v2.10.0, update react-router ([#91](https://github.com/Avunu/automated_subscriptions/issues/91)) ([b87d538](https://github.com/Avunu/automated_subscriptions/commit/b87d53854ddbc31d7234b6aaf1215bf0c2b0887f))
* **deps:** update cross-spawn, zod and follow-redirects in the banking lock ([#93](https://github.com/Avunu/automated_subscriptions/issues/93)) ([e0c4497](https://github.com/Avunu/automated_subscriptions/commit/e0c449734fb00cc1f3c1c0ccaf1f723fd4c50043))

## [16.1.0](https://github.com/Avunu/automated_subscriptions/compare/v16.0.0...v16.1.0) (2026-11-23)


### Features

* show the app's logo in the About dialog, on frappe-nix 2.4.0 ([#62](https://github.com/Avunu/automated_subscriptions/issues/62)) ([7a2a4ef](https://github.com/Avunu/automated_subscriptions/commit/7a2a4ef92c2aa31a9c689eecff71359f5faf6202))


### Bug Fixes

* type the credit-note factor as a float for ty 0.0.92 ([#54](https://github.com/Avunu/automated_subscriptions/issues/54)) ([9bf9563](https://github.com/Avunu/automated_subscriptions/commit/9bf9563c36f1c4644b8f2cc583c68e73d8124aa1))
* use plan row descriptions on invoice lines without a Service Identifier ([#84](https://github.com/Avunu/automated_subscriptions/issues/84)) ([0de1139](https://github.com/Avunu/automated_subscriptions/commit/0de113981957b0f9184e664b9cca91e66ae77c6e))

## [16.0.0](https://github.com/Avunu/automated_subscriptions/compare/v0.0.1...v16.0.0) (2026-10-30)


### Features

* auto billing delay ([bb6dd5b](https://github.com/Avunu/automated_subscriptions/commit/bb6dd5b0c7dba6cc1b0d06757214500a4b14132f))
* Initialize App ([15b9f8a](https://github.com/Avunu/automated_subscriptions/commit/15b9f8a7f011e0f79e9097840ee004569667b9de))
* use days_until_due ([7cdf05b](https://github.com/Avunu/automated_subscriptions/commit/7cdf05b4cac9610455a7ee22653c3672888d4e9b))


### Bug Fixes

* force type conversion on date condition ([70b7294](https://github.com/Avunu/automated_subscriptions/commit/70b7294e2b9bb1134cfddd130037fc1c01e2955e))
* only auto-bill for current invoices ([bbd5ab3](https://github.com/Avunu/automated_subscriptions/commit/bbd5ab3e83e4049b806b9c51ecbc668e64719501))
* only make a Payment Request if Payment Gateway exists ([a0e4ea4](https://github.com/Avunu/automated_subscriptions/commit/a0e4ea423d8607c4de9077083da95143f0312d43))
* **payments:** charge the gateway once per subscription payment request ([#35](https://github.com/Avunu/automated_subscriptions/issues/35)) ([b7a26b5](https://github.com/Avunu/automated_subscriptions/commit/b7a26b587f98cb0cd82c4f5247d0c4219a626a74))
* query type ([88e183f](https://github.com/Avunu/automated_subscriptions/commit/88e183f9a68fb5e8f312d33f83863616756bf257))
* **settings:** drop the unused Auto-billing Delay setting ([#26](https://github.com/Avunu/automated_subscriptions/issues/26)) ([8ae5fd3](https://github.com/Avunu/automated_subscriptions/commit/8ae5fd30c76dcab13e869a5af5bd8284953703d1))


### Continuous Integration

* adopt the shared CI gates ([597aabc](https://github.com/Avunu/automated_subscriptions/commit/597aabcd13335717c8f65f6e8971e7a93134c666))
