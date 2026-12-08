# Host build for the Cashier pay flow. Reuses firmware-common sources; no ESP32 toolchain.
CXX ?= g++
CXXFLAGS ?= -std=c++17 -Wall -Wextra -Werror -O1 -g
CASHIER := ../..
COMMON := ../../../firmware-common
SRC := $(CASHIER)/core/cashier_pay.cpp \
       $(COMMON)/src/mgroup_util.cpp $(COMMON)/src/mgroup_offline_policy.cpp \
       $(COMMON)/src/mgroup_member_cache.cpp $(COMMON)/src/mgroup_pending_queue.cpp \\
       $(COMMON)/src/mgroup_pin_verifier.cpp
INC := -I$(CASHIER)/core -I$(COMMON)/include

test_cashier_pay: test_cashier_pay.cpp $(SRC)
	$(CXX) $(CXXFLAGS) $(INC) $^ -o $@

test: test_cashier_pay
	./test_cashier_pay

clean:
	rm -f test_cashier_pay

.PHONY: test clean
