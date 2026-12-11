# Host build for firmware-common tests. No ESP32 toolchain needed.
CXX ?= g++
CXXFLAGS ?= -std=c++17 -Wall -Wextra -Werror -O1 -g
ROOT := ../..
SRC := $(ROOT)/src/mgroup_util.cpp $(ROOT)/src/mgroup_offline_policy.cpp \
       $(ROOT)/src/mgroup_member_cache.cpp $(ROOT)/src/mgroup_pending_queue.cpp \
       $(ROOT)/src/mgroup_pin_verifier.cpp $(ROOT)/src/mgroup_credentials.cpp \
       $(ROOT)/src/mgroup_setup_code.cpp
INC := -I$(ROOT)/include

test_firmware_common: test_firmware_common.cpp $(SRC)
	$(CXX) $(CXXFLAGS) $(INC) $^ -o $@

test: test_firmware_common
	./test_firmware_common

clean:
	rm -f test_firmware_common

.PHONY: test clean
