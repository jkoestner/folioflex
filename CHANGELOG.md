# Changelog

## [v1.5.3](https://github.com/jkoestner/folioflex/tree/v1.5.3)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.5.2...v1.5.3)

**Enhancements**
- streamline the ui to cache results and cleaner look
- tax report page for realized gains
- tigthen security and auth on website
- add labeled subscribed list to the subscriber page 

**Documentation**
- update packages

**Bug Fixes**
- fix kbb wrapper, which now uses seleniumbase
- add exception handling to mailer to avoid incorrect prices

## [v1.5.2](https://github.com/jkoestner/folioflex/tree/v1.5.2)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.5.1...v1.5.2)

**Enhancements**
- add in RobinHood class using pyhood to authenticate, get account, get trades
- upgrade

**Documentation**

**Bug Fixes**

## [v1.5.1](https://github.com/jkoestner/folioflex/tree/v1.5.1)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.5.0...v1.5.1)

**Enhancements**
- enhance mobile dashboard layout
- use skeleton loading on dashboard instead of dots
- update subscriptions to identify only active subscriptions

**Documentation**

**Bug Fixes**
- fix s&p heatmap

## [v1.5.0](https://github.com/jkoestner/folioflex/tree/v1.5.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.4.0...v1.5.0)

**Enhancements**
- update amazon orders
- add fidelity retirement
- add exclude option for labels in budget
- update security checks

**Documentation**

**Bug Fixes**
- minor bug fixes

## [v1.4.0](https://github.com/jkoestner/folioflex/tree/v1.4.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.3.0...v1.4.0)

**Enhancements**
- add amazon order description update
- restructure budget chart dashboard page
- remove plaid pattern and rewrite plaid server and client into app

**Documentation**
- type hinting on most modules

**Bug Fixes**
- update yfinance compatibility to latest version

## [v1.3.0](https://github.com/jkoestner/folioflex/tree/v1.3.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.2.3...v1.3.0)

**Enhancements**
- update to python 3.12
- switch from .ini to .yml configs
- add user functionality in budget module
- add assets module to track other assets
- add wrappers kelly blue book and zillow for assets
- add loans module tp get loan metrics
- add earnings calendar to stocks page
- update ui layout of dashboard

**Documentation**
- add new README GIFs
- start conversion to type hinting (work in progress)

## [v1.2.3](https://github.com/jkoestner/folioflex/tree/v1.2.3)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.2.2...v1.2.3)

**Enhancements**
- add subscription indentification in budget
- add better charts for budget in dashboard

**Documentation**
- update budget tests

## [v1.2.2](https://github.com/jkoestner/folioflex/tree/v1.2.2)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.2.1...v1.2.2)

**Enhancements**
- add uv to docker image
- update scraper logic

## [v1.2.1](https://github.com/jkoestner/folioflex/tree/v1.2.1)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.2.0...v1.2.1)

**Enhancements**
- refactor dashboard

## [v1.2.0](https://github.com/jkoestner/folioflex/tree/v1.2.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.1.0...v1.2.0)

**Enhancements**
- update fidelity broker
- upgrade the g4f library

**Documentation**
- update README
- add in tests for chat module

## [v1.1.0](https://github.com/jkoestner/folioflex/tree/v1.1.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v1.0.0...v1.1.0)

**Enhancements**
- update dockerfile to be slimmer
- add in custom logging
- upgrade to python 3.9
- format and lint fixes
- add in functionality for vpn in mailer module

**Documentation**
- update README
- add in tests for budget module

## [v1.0.0](https://github.com/jkoestner/folioflex/tree/v1.0.0)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v0.1.4...v1.0.0)

**Enhancements**

**Documentation**
- bumping to 1.0.0

## [v0.1.4](https://github.com/jkoestner/folioflex/tree/v0.1.4)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v0.1.3...v0.1.4)

**Enhancements**
- add in budget module
- add in [plaid](https://plaid.com/) integration
- add in label classification
- convert browser automation to use [seleniumbase](https://github.com/seleniumbase/SeleniumBase)

**Documentation**
- update README

## [v0.1.3](https://github.com/jkoestner/folioflex/tree/v0.1.3)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v0.1.2...v0.1.3)

**Enhancements**
- add in yodlee
- add in chatbot
- add in self hosting site instead of fly.io
- migrate to ruff
- add in manager return chart

**Documentation**
- update README
- updated logging to use configuration file

## [0.1.2](https://github.com/jkoestner/folioflex/tree/v0.1.2)

[Full Changelog](https://github.com/jkoestner/folioflex/compare/v0.1.0...v0.1.2)

**Enhancements**
- add in dividend returns
- add in ybr broker
- add in ib broker
- add in historical stock splits
- enhance test cases to use offline history

**Documentation**
- add in CHANGELOG
